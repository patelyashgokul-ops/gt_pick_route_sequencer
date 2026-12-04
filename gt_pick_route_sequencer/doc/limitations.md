# Product limitations

The product plans one supported picking at a time on a single-floor pedestrian graph using maintained physical coordinates. It uses deterministic heuristic optimization and does not guarantee the mathematically shortest route. The warehouse graph must represent valid physical walking paths; the customer maintains its accuracy.

The application does not measure actual employee movement, picking duration, productivity, payroll reduction or realized financial savings. Walking distance/time savings are estimates. It does not reserve/unreserve stock, change inventory allocation, removal or putaway strategies, execute transfers, validate deliveries, replace standard Inventory, re-optimize already-started pickings or remotely revoke printed documents.

The MVP excludes multi-order wave optimization, multi-floor routing, AI prediction, indoor GPS, employee tracking, live picking progress, robotics/AGVs, native mobile apps, external routing APIs, automatic floor-plan discovery, obstacle detection, real-time congestion avoidance and architectural/safety certification.

Engine hard bounds are 200 distinct picking bins, 5,000 eligible source lines/nodes, 10,000 edges, 100,000 materialized path entries and 32 MiB per input/result JSON. These are guardrails, not a throughput guarantee. Representative 20/100/200-stop measurements are local evidence, not an SLA.

Analytics rejects more than 10,000 publication candidates before the reporting end, 10,000 generated attempts within the interval or 10,000 exception occurrences within it. At most 20 activity rows are sent to the browser. Trends are daily through 63 inclusive days, then weekly. Custom periods permit at most 3,661 inclusive calendar dates ending before year 9999. Separate period savings must not be added as lifetime totals.

Historical orphans are restricted to authorized company Managers; removed warehouses fail closed for analytics. Snapshot integrity protects the supported ORM workflow, not arbitrary privileged direct SQL tampering. Concurrent requests observe their own committed PostgreSQL snapshots. No permanent freshness, cross-request fixed dashboard snapshot or strict serialization with every stock mutation is promised.

Support covers the stated Odoo 20 Community scope. Other editions, major versions and unrelated third-party customizations require separate verification.
