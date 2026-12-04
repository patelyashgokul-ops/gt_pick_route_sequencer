# Troubleshooting

| Message or symptom | Cause and corrective action |
|---|---|
| No active layout | Create, validate and activate one layout for the picking operation's warehouse/company. |
| Missing storage bin mapping | Map every positive reserved source location to an active access node in that operational layout. |
| Invalid connection | Use distinct nodes from the same draft layout with one matching coordinate. Add a junction instead of a diagonal; remove duplicate/reversed links. |
| Disconnected or unreachable path | Connect each active node to the start through valid configured edges, including finish and bin access nodes. |
| No reserved operations | Confirm the picking and reserve available stock through standard Inventory. Positive demand alone is not a reservation. |
| Unsupported operation | Check supported internal/outgoing type, storable products, warehouse sources and exclusions in User guide. Do not bypass eligibility guards. |
| Partial reservation | Review remaining demand; reserve more stock through standard Odoo if appropriate, then regenerate before execution. Only existing eligible reservations are planned. |
| Route stale | Review changed reservations/configuration. Generate and apply a replacement if the picking has not started. Use old snapshots only as references. |
| Picking started | Continue standard inventory execution. Re-optimization after start is outside scope. |
| Permission denied | Ask an administrator to check Pick Route role, allowed companies and access to related picking, stock and warehouse records. Hidden menus do not grant permission. |
| PDF unavailable | Check the supported patched renderer, executable availability to the Odoo service, report URLs and asset accessibility. Provide a sanitized error/log excerpt to support. |
| Calculation limit exceeded | Reduce eligible route size or simplify the configured graph. Do not remove production safeguards. See the documented route/path/JSON bounds. |
| Dashboard limit exceeded | Narrow dates/company scope. More than 10,000 candidates are rejected instead of presenting incomplete totals; warehouse filters may not reduce the preselection candidate count. |
| History absent after uninstall | Uninstallation may delete addon-specific records. Restore only through your established backup process; reinstallation does not restore route history. |

If unresolved, send the information in Support. Never send passwords or administrator credentials.
