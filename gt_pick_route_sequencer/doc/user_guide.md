# User guide

## Planning and publication

Planning supports confirmed/ready internal and outgoing pickings with positive, eligible reserved detailed operations for storable products. Packing, receipts, returns, scrap, inventory adjustments, bypass-reservation sources and entire-package processing are unsupported. Picking must not have started, completed or been cancelled. Backorders are independent pickings and require their own eligible reservations and route.

The original baseline captures standard detailed-operation order (`result_package_id desc, id`) before optimization, preserving repeated location visits. Dijkstra follows configured edges. Deterministic nearest neighbour and bounded 2-opt suggest grouped stops; a valid baseline is retained if the candidate would be longer. There is no guarantee of a global optimum. Every eligible move line remains represented once per route with quantity/UoM and applicable lot, serial, packages and owner.

Supervisors generate and review. Managers apply fresh valid revisions. Applying publishes instructions; it does not reserve, allocate, move or validate stock. Repeated identical generation reuses an intact eligible plan. History retains previous immutable snapshots when a new revision supersedes a publication.

Partial coverage states reserved quantity and remaining demand per move. Only eligible reservations are routed. Do not confuse the plan with fulfillment of the entire demand.

## Maps and instructions

Layout Preview shows configured paths. Route comparison shows original and suggested stored paths on compatible geometry. Select a numbered stop for product assignments; shared access points can represent several stops. Zoom/pan affects display only. The picker workstation lists ordered current instructions and reservation warnings.

Freshness is revalidated by backend entry points for application, current instructions and current PDFs. Relevant reservation, move-line, tracking, demand, eligibility or operational layout changes reject current use. Started/cancelled/completed pickings are also rejected. Reload/recheck before execution. A check is a transaction-time observation, not a permanent freshness guarantee or strict serialization with all stock edits.

Optimized Pick List is for fresh applied instructions. Historical Picking Route — Reference Only preserves the published snapshot with a prominent historical warning. An authorized historical view does not authorize current execution. Printed/downloaded documents cannot be revoked remotely.

## Analytics

Supervisors and Managers open the dashboard with allowed company, warehouse and date filters. Calendar dates use the user's timezone, and week start follows the active language. An individual warehouse or all allowed warehouses can be selected in the UI.

Generated counts, genuine application event counts and distinct selected pickings differ. Savings select the latest eligible publication per picking before the reporting end cutoff, then include only selected publications inside the interval. Three applications saving 50, 70 and 90 m count three application events but select 90 m savings if the final application falls inside the interval. Drafts and blocked attempts contribute no applied savings. Verified projections exclude invalid data with a disclosed quality warning.

Weighted improvement is total estimated distance saved divided by total original distance, or zero when the denominator is zero. Estimated time savings sum each selected route's own distance/speed result. Independently selected periods are not additive; rerun the complete desired interval. Warehouse comparison and authorized drill-downs use the same reporting policy. Historical reports do not assert present route freshness.

Exception analytics covers persisted expected generation failures from the recorded UI workflow and stored warnings. Access errors, unexpected programming failures and the legacy raising API are not recorded as blocked attempts. Empty metrics do not imply that all possible errors were logged.
