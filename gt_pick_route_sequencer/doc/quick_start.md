# Quick start

Use a training database first and sign in as a Pick Route Manager.

1. Open Inventory → Pick Route Sequencer → Warehouse Layouts and create a draft with a unique code, company and warehouse. Set walking speed in metres per second.
2. Add aisles, then walking nodes with explicit X/Y metre coordinates. Numeric zero is valid. Add a node at every turn.
3. Add explicit horizontal or vertical walking connections. Endpoints must belong to the layout; distance is derived automatically.
4. Map each actual internal stock source location to its access node in Bin Mappings. Several bins may share an access node. Add optional rack, shelf, bin and manual priority values.
5. Select start and finish nodes. They may be the same station. Validate Layout, correct every finding, inspect Layout Preview, then Activate Layout.
6. In Inventory's operation type configuration, enable route sequencing for a supported internal or outgoing operation. Receipts, packing operations, returns, scrap and entire-package operations are excluded.
7. Create and confirm a standard picking with storable products. Reserve stock with standard Inventory. Every eligible reserved source location must have a mapping.
8. On the picking use Generate Route. Review reservation coverage, original/suggested distances, exceptions and route comparison. Select numbered stops to inspect individual products and tracking details; use map zoom/pan as needed.
9. A Manager applies the eligible fresh draft. Open current picker instructions and print Optimized Pick List. Check revision and validity immediately before execution.
10. Execute the transfer with standard Inventory. Marking operations picked makes the route unsuitable for new pre-execution instructions. The route does not validate the transfer.

If reservations or layout change before picking starts, generate and apply a replacement. Earlier published revisions remain historical references. Do not use a historical PDF as current instructions.

Illustrative square: S=(0,0), A=(0,10), B=(10,10), C=(10,0), with four 10 m perimeter connections and start/finish S. A→C→B walks 60 m; A→B→C walks 40 m. At 1 m/s this saves an estimated 20 seconds (33.333…%). The actual baseline follows standard detailed-operation order; do not reorder real operations to reproduce this example.
