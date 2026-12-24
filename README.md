# CSCI 599 Agentic AI Assignments

Private repository for the four individual assignments of CSCI 599 Agentic AI (Fall 2026).

**Status: final.** All four assignments are complete and submitted, and the course has ended. The repository is kept as a read-only archive.

## Assignments

| Assignment | Project | Main technologies |
| --- | --- | --- |
| [Assignment 1](assignment1/README.md) | Tool-using agent: answers questions over HTTP and chains tools from three MCP servers (files, weather, web search) | FastAPI, LangGraph, MCP, OpenAI, Cloud Run |
| [Assignment 2](assignment2/README.md) | Multi-agent assistant about Python Enhancement Proposals: a supervisor routes to research, summary and data agents | LangGraph, RAG with Chroma, Tavily MCP, model routing across Gemini, OpenAI and Anthropic, Firestore, Cloud Run |
| [Assignment 3](assignment3/README.md) | Personal assistant on Telegram and the web, with calendar, email, briefings and alerts | Hermes Agent, routing between a local Gemma model and a cloud model, Tailscale, Cloud Run |
| [Assignment 4](assignment4/README.md) | Countersign, the capstone: an accounts-payable exception desk that investigates invoices and proposes decisions for a human controller | LangGraph, A2A, agentic RAG, long-term memory, PostgreSQL with pgvector, Cloud Run |

Each assignment README describes the design, setup, evaluation and known limitations of its project.

## Online services

All cloud deployments were shut down in December 2026, after grading, and the API keys they used were revoked. Service URLs and "live" statements inside the assignment directories describe the state at submission; they no longer work.

To run a project again, follow the setup section of its README with your own API keys. Copy its `.env.example` to `.env`, and never commit `.env`. Deploying again also needs a new Google Cloud project.

## Repository layout

Each assignment directory is self-contained: it has its own instructions, dependencies, tests, documentation and evidence, and it works when copied alone to another location.

| Path | Content |
| --- | --- |
| `assignmentN/README.md` | Project description, setup and results |
| `assignmentN/PROCESS_LOG.md` | Process log submitted with the assignment |
| `assignmentN/planning/` | Requirements, decision records, prompts and test evidence |
| `assignmentN/AGENTS.md` | Working rules for coding agents |
| `.github/workflows/` | Offline checks for Assignments 1, 3 and 4; they use no credentials |

The status notes under `planning/` are historical records and were not updated after submission.

## Use

This is individual coursework. Keep the repository private, and do not share its source with other students.
