# India Night Trader architecture

```mermaid
flowchart LR
    Feed["Synthetic replay or quote file"] --> Engine["Python paper engine"]
    Engine --> DB[("SQLite")]
    Engine --> Report["Published report.json"]
    Engine --> HTML["Offline HTML report"]
    Report --> API["Local FastAPI read-only API"]
    API --> UI["React + TypeScript dashboard"]
```

The engine, database, and offline reports exist today. The API and dashboard are planned. Running sessions are independent of the browser. All trades are simulated.

- [Decisions](decisions.md)
- [Build plan](roadmap.md)
- [Build progress](progress.md)
- [Read-only market-data plan](market-data.md)
- [Supervised Kotak execution test](live-execution.md)
