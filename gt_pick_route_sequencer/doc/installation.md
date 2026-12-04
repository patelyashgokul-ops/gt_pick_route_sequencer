# Installation

Use Odoo 20 Community and its supported Python/PostgreSQL environment. Install standard Inventory (`stock`) and Web (`web`); dependencies install automatically. No extra production Python or JavaScript package is required beyond the Odoo environment. Enterprise and other Odoo major versions are outside scope.

1. Back up your database and filestore before a production installation or update.
2. Extract the package so `gt_pick_route_sequencer/__manifest__.py` is directly under a directory on `addons_path`. Avoid a second nested addon directory.
3. Restart Odoo, enable developer mode, update the Apps list, search for **Pick Route Sequencer**, and install it. For a command-line installation use your environment's Odoo executable with `-d <database> -i gt_pick_route_sequencer --stop-after-init --without-demo` and the configured addons path.
4. In Settings → Users, assign the appropriate Pick Route group. User reads permitted published instructions and history; Supervisor also generates/reviews routes and accesses analytics; Manager also configures layouts and applies routes. Manager implies Inventory Manager, so assign it deliberately. Standard Inventory users retain normal stock workflows without route approval.
5. Open Inventory → Pick Route Sequencer. Begin with Warehouse Layouts. Routing is disabled by default on operation types.

PDFs require the report renderer supported by your Odoo deployment: the verification environment uses wkhtmltopdf 0.12.6 with patched Qt. Ensure the Odoo service can execute it and reach its report assets. An HTML report preview does not establish working PDF generation.

A no-demo installation creates no sample layouts, route plans or reserved demo picking. Optional demo data belongs in a separate training database; it creates a dedicated warehouse, real sample stock reservations, applied history and a recorded exception.

For updates, preserve the database and filestore, replace the addon directory, restart and run `-u gt_pick_route_sequencer --stop-after-init`. Version 20.0.5.0.1 is a maintenance update to the existing 20.0.5.0.0 development baseline and preserves its reporting migration and historical snapshot schema. No earlier commercial release or unsupported major-version migration is claimed.

Uninstalling may delete addon layouts and route history. Reinstallation is a fresh setup and is not a history recovery method.
