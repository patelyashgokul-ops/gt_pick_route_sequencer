# Warehouse configuration

Each layout belongs to one warehouse and company. Configure warehouses independently, including two warehouses in the same company. An activation replaces that warehouse's previous operational layout atomically.

Coordinates are physical metres, rounded to three decimals, finite and within ±100,000 metres. Use one consistent origin and axis orientation; X increases horizontally and Y vertically in the configured geometry. The map projects coordinates to screen space; it is not a surveyed architectural plan.

Walking nodes represent stations, junctions and storage access points. Connections are explicit, undirected, rectilinear edges: one coordinate must match and the endpoints must differ. Add a junction at a turn instead of a diagonal edge. Distance is calculated from endpoints, never from visual proximity. Self-links, repeated/reversed duplicates and zero-length edges are rejected.

An aisle groups locations. A bin maps an actual internal location within the warehouse hierarchy to an access node. Coordinate information comes from that node. Shared access nodes are supported; individual move lines remain separate. Manual priority resolves routing ties; it does not alter stock removal strategies or the original stock sequence.

Select active start and finish nodes and set walking speed between 0.1 and 3 metres/second. All active nodes and mapped access points must be connected to the start. Validate Layout provides findings; Layout Preview helps inspect geometry but does not replace validation.

Activated and archived operational geometry is immutable. Use Create New Revision, adjust the draft, validate and activate it. When moving connected nodes in a draft, remove affected connections first, move the nodes, then recreate valid connections; intermediate diagonal or zero-length connections are rejected. Do not attempt imports or direct edits to bypass revision controls. A replacement layout makes earlier route inputs unsuitable for current use, while historical paths retain their stored geometry.

Bounds: 5,000 nodes, 10,000 edges/bins for configuration; generation permits 200 distinct picking bins and 5,000 eligible source lines. Complete path expansion and input/result size are bounded separately; see Limitations. A graph within count limits can still exceed route expansion limits.
