"""The weekly deployment cost estimated from list prices and measured quantities (check T-GATE-58, ADR 0186).

The owner chose estimated prices in place of the billing export that scripts/weekly_cost.py reads (prompt record
2026-12-09T094700Z), so this tool builds the line items itself:

- gather reads, with the operator's gcloud sign-in, the quantities of the window from Cloud Monitoring (Cloud Run
  billable instance time and requests per service, billable instance time per job, Cloud Logging bytes ingested,
  Cloud SQL database/up), the configuration (service and job limits, the Cloud SQL tier, disk and backups, enabled
  secret versions, scheduler jobs, Artifact Registry storage, uptime checks) and the list prices of the Cloud Billing
  Catalog API (USD, us-central1 or global SKUs). It writes them to one JSON file. The project id and number are
  replaced before writing, and the file is refused if either still appears.
- compute turns that file and a model-spend file into the record (schema a4-weekly-cost-estimate/1): one line per
  item with its SKU, unit price, unit and quantity; each free tier as its own line; window and weekly totals, gross
  and net of free tiers; Cloud SQL running throughout; the model API line apart. Standard library only, no network.

Commands (from the assignment directory)::

    python3 scripts/weekly_cost_estimate.py gather --out QUANTITIES.json [--start ISO] [--end ISO]
    python3 scripts/weekly_cost_estimate.py compute QUANTITIES.json --model-spend FILE --out planning/evidence/NAME.json

The model-spend file is {"claude_usd": text, "gemini_usd": text, "period_start_utc": ISO, "period_end_utc": ISO,
"basis": text, "source": text}: list-price spend of the deployed system's model calls in that period. compute exits
0 when every check passes, 1 when the record is written with a failed check, 2 when nothing is written.
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
import urllib.parse
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

SCHEMA = "a4-weekly-cost-estimate/1"
QUANTITIES_SCHEMA = "a4-weekly-cost-quantities/1"
REGION = "us-central1"
DEPLOY_EVENT_ID = "20261125T064351" + "486926Z-change-407cbbd44a"
DEFAULT_START = "2026-11-25T06:43:51Z"
DEFAULT_END = "2026-12-09T08:00:00Z"
SECONDS_PER_MONTH = Decimal("2629800")  # 30.4375 days, the mean month the catalog's monthly units assume
SECONDS_PER_WEEK = Decimal(7 * 86400)
GIB = Decimal(1024**3)
# The monthly free tier of Cloud Run request-based services, from planning/evidence/m0-verified-facts-20261119.json
# (Cloud Run pricing page read 2026-11-19); the catalog lists the request tier itself.
CLOUD_RUN_FREE = {"vcpu_seconds": Decimal(180000), "gib_seconds": Decimal(360000)}
CLOUD_RUN_FREE_SOURCE = "planning/evidence/m0-verified-facts-20261119.json (Cloud Run pricing page, 2026-11-19)"
# The catalog SKUs each line reads, by service and exact description.
SKUS = {
    "run_cpu": ("Cloud Run", "Services CPU (Request-based billing)"),
    "run_memory": ("Cloud Run", "Services Memory (Request-based billing)"),
    "run_requests": ("Cloud Run", "Requests"),
    "job_cpu": ("Cloud Run", "Jobs CPU in us-central1"),
    "job_memory": ("Cloud Run", "Jobs Memory in us-central1"),
    "sql_micro": ("Cloud SQL", "Cloud SQL for PostgreSQL: Zonal - Micro instance in Americas"),
    "sql_ssd": ("Cloud SQL", "Cloud SQL for PostgreSQL: Zonal - Standard storage in Americas"),
    "secret_versions": ("Secret Manager", "Secret version replica storage"),
    "scheduler_jobs": ("Cloud Scheduler", "Jobs"),
    "registry_storage": ("Artifact Registry", "Artifact Registry Storage"),
    "log_storage": ("Cloud Logging", "Log Storage cost"),
    "uptime_checks": ("Cloud Monitoring", "Monitoring Uptime Checks"),
}
CATALOG_SERVICES = sorted({service for service, _ in SKUS.values()})
SQL_TIER_SKU = {"db-f1-micro": "sql_micro"}
SQL_DISK_SKU = {"PD_SSD": "sql_ssd"}
SIX = Decimal("0.000001")


def money(value: Decimal) -> str:
    return str(value.quantize(SIX, rounding=ROUND_HALF_UP))


def parse_time(text: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


# gather


def _run(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout


def _gcloud_json(*args: str) -> Any:
    return json.loads(_run(["gcloud", *args, "--format=json"]))


def _api(url: str, token: str) -> Any:
    return json.loads(_run(["curl", "-s", "-m", "120", "-H", f"Authorization: Bearer {token}", url]))


def _series(
    project: str,
    token: str,
    metric: str,
    resource: str,
    group: str | None,
    start: str,
    end: str,
    aligner: str = "ALIGN_SUM",
) -> dict[str, float]:
    period = int((parse_time(end) - parse_time(start)).total_seconds())
    query = {
        "filter": f'metric.type="{metric}" AND resource.type="{resource}"',
        "interval.startTime": start,
        "interval.endTime": end,
        "aggregation.alignmentPeriod": f"{period}s",
        "aggregation.perSeriesAligner": aligner,
        "aggregation.crossSeriesReducer": "REDUCE_SUM" if aligner == "ALIGN_SUM" else "REDUCE_MEAN",
    }
    if group:
        query["aggregation.groupByFields"] = f"resource.label.{group}"
    answer = _api(
        f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries?{urllib.parse.urlencode(query)}", token
    )
    if "error" in answer:
        raise RuntimeError(f"monitoring read failed for {metric}: {answer['error'].get('status')}")
    totals: dict[str, float] = {}
    for series in answer.get("timeSeries", []):
        key = (series.get("resource", {}).get("labels") or {}).get(group, "all") if group else "all"
        for point in series.get("points", []):
            value = point["value"]
            totals[key] = totals.get(key, 0.0) + float(value.get("doubleValue", value.get("int64Value", 0)))
    return totals


def _catalog(token: str) -> dict[str, Any]:
    ids: dict[str, str] = {}
    page = ""
    while True:
        answer = _api(
            "https://cloudbilling.googleapis.com/v1/services?pageSize=5000" + (f"&pageToken={page}" if page else ""),
            token,
        )
        for service in answer.get("services", []):
            if service["displayName"] in CATALOG_SERVICES:
                ids[service["displayName"]] = service["serviceId"]
        page = answer.get("nextPageToken", "")
        if not page:
            break
    prices: dict[str, Any] = {}
    for key, (service, description) in SKUS.items():
        page, found = "", []
        while True:
            answer = _api(
                f"https://cloudbilling.googleapis.com/v1/services/{ids[service]}/skus?pageSize=5000"
                f"&currencyCode=USD" + (f"&pageToken={page}" if page else ""),
                token,
            )
            for sku in answer.get("skus", []):
                regions = sku.get("serviceRegions", [])
                if sku["description"] == description and (REGION in regions or "global" in regions):
                    found.append(sku)
            page = answer.get("nextPageToken", "")
            if not page:
                break
        if len(found) != 1:
            raise RuntimeError(f"{len(found)} catalog SKUs match {service}: {description}")
        info = found[0]["pricingInfo"][0]
        expression = info["pricingExpression"]
        prices[key] = {
            "service": service,
            "description": description,
            "sku_id": found[0]["skuId"],
            "unit": expression["usageUnitDescription"],
            "effective_time": info.get("effectiveTime"),
            "tiers": [
                {
                    "start": str(tier["startUsageAmount"]),
                    "usd": str(
                        Decimal(tier["unitPrice"].get("units", "0"))
                        + Decimal(tier["unitPrice"].get("nanos", 0)) / Decimal(10**9)
                    ),
                }
                for tier in expression["tieredRates"]
            ],
        }
    return prices


def gather(out: Path, start: str, end: str) -> int:
    if out.exists():
        print(f"refused: {out.name} exists", file=sys.stderr)
        return 2
    project = _run(["gcloud", "config", "get-value", "project"]).strip()
    number = _run(["gcloud", "projects", "describe", project, "--format=value(projectNumber)"]).strip()
    token = _run(["gcloud", "auth", "print-access-token"]).strip()
    region = f"--region={REGION}"
    services = {
        item["metadata"]["name"]: item["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]
        for item in _gcloud_json("run", "services", "list", region, f"--project={project}")
    }
    jobs = {
        item["metadata"]["name"]: item["spec"]["template"]["spec"]["template"]["spec"]["containers"][0]["resources"][
            "limits"
        ]
        for item in _gcloud_json("run", "jobs", "list", region, f"--project={project}")
    }
    sql = [
        {
            "tier": item["settings"]["tier"],
            "edition": item["settings"].get("edition"),
            "disk_gb": item["settings"]["dataDiskSizeGb"],
            "disk_type": item["settings"]["dataDiskType"],
            "backups": item["settings"].get("backupConfiguration", {}).get("enabled", False),
            "availability": item["settings"].get("availabilityType"),
            "activation": item["settings"].get("activationPolicy"),
        }
        for item in _gcloud_json("sql", "instances", "list", f"--project={project}")
    ]
    versions = 0
    for secret in _gcloud_json("secrets", "list", f"--project={project}"):
        name = secret["name"].rsplit("/", 1)[-1]
        versions += len(
            _gcloud_json("secrets", "versions", "list", name, f"--project={project}", "--filter=state=ENABLED")
        )
    scheduler = len(_gcloud_json("scheduler", "jobs", "list", f"--location={REGION}", f"--project={project}"))
    registry = sum(
        int(item.get("sizeBytes", 0))
        for item in _gcloud_json("artifacts", "repositories", "list", f"--project={project}")
    )
    uptime = [
        {"period": item.get("period"), "regions": len(item.get("selectedRegions") or []) or 6}
        for item in _gcloud_json("monitoring", "uptime", "list-configs", f"--project={project}")
    ]
    document = {
        "schema": QUANTITIES_SCHEMA,
        "gathered_utc": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": {"start_utc": start, "end_utc": end, "start_event": DEPLOY_EVENT_ID},
        "measured": {
            "service_billable_seconds": _series(
                project,
                token,
                "run.googleapis.com/container/billable_instance_time",
                "cloud_run_revision",
                "service_name",
                start,
                end,
            ),
            "service_requests": _series(
                project, token, "run.googleapis.com/request_count", "cloud_run_revision", "service_name", start, end
            ),
            "job_billable_seconds": _series(
                project,
                token,
                "run.googleapis.com/container/billable_instance_time",
                "cloud_run_job",
                "job_name",
                start,
                end,
            ),
            "log_bytes_ingested": _series(
                project, token, "logging.googleapis.com/billing/bytes_ingested", "global", None, start, end
            ).get("all", 0.0),
            "sql_up_mean": _series(
                project,
                token,
                "cloudsql.googleapis.com/database/up",
                "cloudsql_database",
                None,
                start,
                end,
                aligner="ALIGN_MEAN",
            ).get("all"),
            "metrics": {
                "service_billable_seconds": "run.googleapis.com/container/billable_instance_time, cloud_run_revision, "
                "ALIGN_SUM over the window, summed per service_name",
                "service_requests": "run.googleapis.com/request_count, cloud_run_revision, ALIGN_SUM, per service_name",
                "job_billable_seconds": "run.googleapis.com/container/billable_instance_time, cloud_run_job, ALIGN_SUM,"
                " per job_name",
                "log_bytes_ingested": "logging.googleapis.com/billing/bytes_ingested, global, ALIGN_SUM",
                "sql_up_mean": "cloudsql.googleapis.com/database/up, cloudsql_database, ALIGN_MEAN over the window",
            },
        },
        "configuration": {
            "services": services,
            "jobs": jobs,
            "sql": sql,
            "secret_versions_enabled": versions,
            "scheduler_jobs": scheduler,
            "registry_bytes": registry,
            "uptime_checks": uptime,
        },
        "prices": _catalog(token),
        "price_source": "Cloud Billing Catalog API v1 (services.skus.list), USD list prices, us-central1 or global",
    }
    text = json.dumps(document, indent=1, sort_keys=True)
    if project in text or (number and number in text):
        print("refused: the project id or number would be written", file=sys.stderr)
        return 2
    out.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


# compute


def _memory_gib(limit: str) -> Decimal:
    units = {"Gi": Decimal(1), "Mi": Decimal(1) / Decimal(1024), "G": Decimal(10**9) / GIB, "M": Decimal(10**6) / GIB}
    for suffix, factor in units.items():
        if limit.endswith(suffix):
            return Decimal(limit[: -len(suffix)]) * factor
    return Decimal(limit) / GIB


def _price(prices: dict[str, Any], key: str) -> tuple[Decimal, Decimal, dict[str, Any]]:
    """The paid unit price of a SKU and the free amount before it (the catalog's first tier at 0 USD)."""
    sku = prices[key]
    tiers = sku["tiers"]
    free = Decimal(0)
    if len(tiers) > 1 and Decimal(tiers[0]["usd"]) == 0:
        free = Decimal(tiers[1]["start"])
        paid = Decimal(tiers[1]["usd"])
    else:
        paid = Decimal(tiers[-1]["usd"])
    return paid, free, sku


def _line(item: str, key: str, prices: dict[str, Any], quantity: Decimal, note: str | None = None) -> dict[str, Any]:
    paid, _free, sku = _price(prices, key)
    line = {
        "item": item,
        "sku": sku["description"],
        "sku_id": sku["sku_id"],
        "unit": sku["unit"],
        "unit_price_usd": format(paid, "f"),
        "quantity": str(quantity.quantize(Decimal("0.001"))),
        "gross_usd": money(paid * quantity),
    }
    if note:
        line["note"] = note
    return line


def _free(item: str, amount: Decimal, unit_price: Decimal, used: Decimal, unit: str, source: str) -> dict[str, Any]:
    applied = min(amount, used)
    return {
        "item": item,
        "free_amount": str(amount.quantize(Decimal("0.001"))),
        "unit": unit,
        "applied_quantity": str(applied.quantize(Decimal("0.001"))),
        "unit_price_usd": format(unit_price, "f"),
        "credit_usd": money(-(applied * unit_price)),
        "source": source,
    }


def compute(quantities: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    window = quantities["window"]
    seconds = Decimal(int((parse_time(window["end_utc"]) - parse_time(window["start_utc"])).total_seconds()))
    months = seconds / SECONDS_PER_MONTH
    hours = seconds / Decimal(3600)
    measured, config, prices = quantities["measured"], quantities["configuration"], quantities["prices"]
    lines: list[dict[str, Any]] = []
    free: list[dict[str, Any]] = []
    problems: list[str] = []
    run_cpu = run_mem = run_req = Decimal(0)
    for name, limits in sorted(config["services"].items()):
        billable = Decimal(str(measured["service_billable_seconds"].get(name, 0)))
        cpu = billable * Decimal(str(limits.get("cpu", "1")))
        mem = billable * _memory_gib(limits.get("memory", "512Mi"))
        requests = Decimal(str(measured["service_requests"].get(name, 0)))
        run_cpu, run_mem, run_req = run_cpu + cpu, run_mem + mem, run_req + requests
        lines.append(
            _line(
                f"Cloud Run service {name}: CPU",
                "run_cpu",
                prices,
                cpu,
                f"billable instance seconds {billable.quantize(Decimal('0.1'))} x {limits.get('cpu')} vCPU",
            )
        )
        lines.append(
            _line(
                f"Cloud Run service {name}: memory",
                "run_memory",
                prices,
                mem,
                f"billable instance seconds x {limits.get('memory')}",
            )
        )
        lines.append(_line(f"Cloud Run service {name}: requests", "run_requests", prices, requests))
    cpu_price, _, cpu_sku = _price(prices, "run_cpu")
    mem_price, _, mem_sku = _price(prices, "run_memory")
    req_price, req_free, req_sku = _price(prices, "run_requests")
    free.append(
        _free(
            "Cloud Run services: CPU free tier",
            CLOUD_RUN_FREE["vcpu_seconds"] * months,
            cpu_price,
            run_cpu,
            cpu_sku["unit"],
            CLOUD_RUN_FREE_SOURCE,
        )
    )
    free.append(
        _free(
            "Cloud Run services: memory free tier",
            CLOUD_RUN_FREE["gib_seconds"] * months,
            mem_price,
            run_mem,
            mem_sku["unit"],
            CLOUD_RUN_FREE_SOURCE,
        )
    )
    free.append(
        _free(
            "Cloud Run services: requests free tier",
            req_free * months,
            req_price,
            run_req,
            req_sku["unit"],
            "catalog tier start of the Requests SKU, per month",
        )
    )
    for name in sorted(set(config["jobs"]) | set(measured["job_billable_seconds"])):
        listed = name in config["jobs"]
        limits = config["jobs"].get(name, {"cpu": "1", "memory": "512Mi"})
        billable = Decimal(str(measured["job_billable_seconds"].get(name, 0)))
        assumed = "" if listed else "; the job is no longer listed, so 1 vCPU and 512Mi are assumed"
        lines.append(
            _line(
                f"Cloud Run job {name}: CPU",
                "job_cpu",
                prices,
                billable * Decimal(str(limits.get("cpu", "1"))),
                f"billable seconds {billable.quantize(Decimal('0.1'))} x {limits.get('cpu')} vCPU{assumed}",
            )
        )
        lines.append(
            _line(
                f"Cloud Run job {name}: memory",
                "job_memory",
                prices,
                billable * _memory_gib(limits.get("memory", "512Mi")),
                f"billable seconds x {limits.get('memory')}{assumed}",
            )
        )
    for instance in config["sql"]:
        tier_key = SQL_TIER_SKU.get(instance["tier"])
        disk_key = SQL_DISK_SKU.get(instance["disk_type"])
        if tier_key is None or disk_key is None or instance.get("availability") != "ZONAL":
            problems.append(
                f"no SKU mapping for the Cloud SQL tier {instance['tier']}, disk {instance['disk_type']},"
                f" availability {instance.get('availability')}"
            )
            continue
        lines.append(
            _line(
                f"Cloud SQL instance ({instance['tier']}, {instance.get('edition')})",
                tier_key,
                prices,
                hours,
                "instance hours over the window (activation ALWAYS); its public IPv4 address is charged"
                " only while the instance is idle (Cloud SQL pricing page), so no IPv4 line",
            )
        )
        lines.append(
            _line(
                "Cloud SQL storage",
                disk_key,
                prices,
                Decimal(instance["disk_gb"]) * months,
                f"{instance['disk_gb']} GB x window months",
            )
        )
        if instance.get("backups"):
            problems.append("Cloud SQL backups are enabled but not priced")
    paid, free_amount, sku = _price(prices, "secret_versions")
    versions = Decimal(config["secret_versions_enabled"])
    lines.append(
        _line(
            "Secret Manager: active secret versions",
            "secret_versions",
            prices,
            versions * months,
            f"{versions} enabled versions x window months; access operations are not measured and are taken"
            " as inside the monthly free 10,000",
        )
    )
    free.append(
        _free(
            "Secret Manager: free versions",
            free_amount * months,
            paid,
            versions * months,
            sku["unit"],
            "catalog tier start of the SKU",
        )
    )
    paid, free_amount, sku = _price(prices, "scheduler_jobs")
    job_days = Decimal(config["scheduler_jobs"]) * seconds / Decimal(86400)
    lines.append(_line("Cloud Scheduler jobs", "scheduler_jobs", prices, job_days, "jobs x window days (job-days)"))
    free.append(
        _free(
            "Cloud Scheduler: free job-days",
            free_amount * months,
            paid,
            job_days,
            sku["unit"],
            "catalog tier start of the SKU, per month",
        )
    )
    paid, free_amount, sku = _price(prices, "registry_storage")
    stored = Decimal(config["registry_bytes"]) / GIB * months
    lines.append(
        _line(
            "Artifact Registry storage",
            "registry_storage",
            prices,
            stored,
            "storage at gathering time x window months (overstates earlier days)",
        )
    )
    free.append(
        _free(
            "Artifact Registry: free storage",
            free_amount * months,
            paid,
            stored,
            sku["unit"],
            "catalog tier start of the SKU, per month",
        )
    )
    paid, free_amount, sku = _price(prices, "log_storage")
    logs = Decimal(str(measured["log_bytes_ingested"])) / GIB
    lines.append(_line("Cloud Logging ingestion", "log_storage", prices, logs))
    free.append(
        _free(
            "Cloud Logging: free ingestion",
            free_amount * months,
            paid,
            logs,
            sku["unit"],
            "catalog tier start of the SKU, per month",
        )
    )
    paid, free_amount, sku = _price(prices, "uptime_checks")
    executions = Decimal(0)
    for check in config["uptime_checks"]:
        period = Decimal(str(check["period"]).rstrip("s"))
        executions += seconds / period * Decimal(check["regions"])
    lines.append(
        _line(
            "Cloud Monitoring uptime checks",
            "uptime_checks",
            prices,
            executions,
            "window seconds / period x checker regions; Google Cloud metrics carry no charge",
        )
    )
    free.append(
        _free(
            "Cloud Monitoring: free uptime executions",
            free_amount * months,
            paid,
            executions,
            sku["unit"],
            "catalog tier start of the SKU, per month",
        )
    )
    gross = sum((Decimal(line["gross_usd"]) for line in lines), Decimal(0))
    credits = sum((Decimal(item["credit_usd"]) for item in free), Decimal(0))
    sql_up = measured.get("sql_up_mean")
    sql_ok = sql_up is not None and Decimal(str(sql_up)) >= Decimal("0.99")
    if not sql_ok:
        problems.append(f"Cloud SQL database/up mean over the window is {sql_up}, below 0.99")
    days = seconds / Decimal(86400)
    if days < 7:
        problems.append(f"the window is {days} days, fewer than seven")
    weekly = SECONDS_PER_WEEK / seconds
    period_seconds = Decimal(
        int((parse_time(model["period_end_utc"]) - parse_time(model["period_start_utc"])).total_seconds())
    )
    claude, gemini = Decimal(model["claude_usd"]), Decimal(model["gemini_usd"])
    return {
        "schema": SCHEMA,
        "label": "estimate from list prices and measured quantities, not a bill (ADR 0186)",
        "method_note": "T-GATE-58 names the billing export; the owner chose estimates instead (prompt record "
        "2026-12-09T094700Z), so scripts/weekly_cost.py was not used",
        "window": {
            **window,
            "seconds": str(seconds),
            "days": str(days.quantize(Decimal("0.0001"))),
            "months": str(months.quantize(Decimal("0.0001"))),
        },
        "cloud_sql_running_throughout": {"database_up_mean": sql_up, "passed": sql_ok},
        "price_source": quantities["price_source"],
        "prices_gathered_utc": quantities["gathered_utc"],
        "measured_metrics": measured["metrics"],
        "lines": lines,
        "free_tiers": free,
        "totals": {
            "window_gross_usd": money(gross),
            "window_free_tier_usd": money(credits),
            "window_net_usd": money(gross + credits),
            "weekly_gross_usd": money(gross * weekly),
            "weekly_net_usd": money((gross + credits) * weekly),
        },
        "model_api": {
            "claude_usd": money(claude),
            "gemini_usd": money(gemini),
            "total_usd": money(claude + gemini),
            "period_start_utc": model["period_start_utc"],
            "period_end_utc": model["period_end_utc"],
            "weekly_at_campaign_load_usd": money((claude + gemini) * SECONDS_PER_WEEK / period_seconds),
            "basis": model["basis"],
            "source": model["source"],
        },
        "problems": problems,
        "passed": not problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    gathering = commands.add_parser("gather")
    gathering.add_argument("--out", type=Path, required=True)
    gathering.add_argument("--start", default=DEFAULT_START)
    gathering.add_argument("--end", default=DEFAULT_END)
    computing = commands.add_parser("compute")
    computing.add_argument("quantities", type=Path)
    computing.add_argument("--model-spend", type=Path, required=True)
    computing.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if arguments.command == "gather":
        return gather(arguments.out, arguments.start, arguments.end)
    if arguments.out.exists():
        print(f"refused: {arguments.out.name} exists", file=sys.stderr)
        return 2
    try:
        quantities = json.loads(arguments.quantities.read_text(encoding="utf-8"))
        model = json.loads(arguments.model_spend.read_text(encoding="utf-8"))
        if quantities.get("schema") != QUANTITIES_SCHEMA:
            raise ValueError("not a quantities file")
        record = compute(quantities, model)
    except (OSError, ValueError, KeyError) as error:
        print(f"unreadable input: {error}", file=sys.stderr)
        return 2
    arguments.out.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(record["totals"]))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
