# EV-2 plan quality

- Rotas compared: 12
- Minus hours of permanent staff: solver 563.1 h, baseline 649.9 h
- Weekend and evening spread: solver 46, baseline 73
- Solver never worse than baseline: yes
- Hard-rule violations: solver 0, baseline 0
- Result: passed

| Config | Scope | Week | Status | Minus h solver | Minus h baseline | Spread solver | Spread baseline | Plus h solver | Plus h baseline | External solver | External baseline |
|---|---|---|---|---|---|---|---|---|---|---|---|
| three_venues | service | 50 | optimal | 54.5 | 62.8 | 3 | 8 | 0.5 | 54.3 | 10 | 4 |
| three_venues | service | 51 | optimal | 70.3 | 78.7 | 3 | 7 | 0.4 | 56.8 | 8 | 2 |
| three_venues | service | 52 | optimal | 70.3 | 78.7 | 3 | 7 | 0.4 | 56.8 | 8 | 2 |
| three_venues | service | 53 | optimal | 70.3 | 78.8 | 4 | 9 | 1.2 | 67.3 | 10 | 3 |
| three_venues | kitchen | 50 | optimal | 25.6 | 34.9 | 1 | 4 | 0.1 | 22.8 | 7 | 6 |
| three_venues | kitchen | 51 | optimal | 19.3 | 36.2 | 5 | 5 | 0.1 | 28.9 | 9 | 8 |
| three_venues | kitchen | 52 | optimal | 30.9 | 40.1 | 1 | 4 | 0.1 | 22.8 | 7 | 6 |
| three_venues | kitchen | 53 | optimal | 17.4 | 35.4 | 4 | 5 | 1.9 | 15.4 | 10 | 11 |
| single_venue | all | 50 | optimal | 45.6 | 45.6 | 6 | 6 | 5.6 | 12.6 | 10 | 9 |
| single_venue | all | 51 | optimal | 55.7 | 55.7 | 5 | 6 | 5.6 | 12.6 | 8 | 8 |
| single_venue | all | 52 | optimal | 55.7 | 55.7 | 5 | 6 | 5.6 | 12.6 | 8 | 8 |
| single_venue | all | 53 | optimal | 47.5 | 47.5 | 6 | 6 | 1.1 | 1.1 | 13 | 13 |
