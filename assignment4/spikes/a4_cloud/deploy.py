"""Deploys the throwaway resources of spikes A-4, A-1 and A-8 (dry run unless --live). See README.md."""

from cloudspike.deploy import main

if __name__ == "__main__":
    raise SystemExit(main())
