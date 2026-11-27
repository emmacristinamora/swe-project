# Data Statement

Where every dataset comes from, under which licence, how it is used, and what it cannot tell.

| Dataset | Source | Licence | Used in | Role |
|---|---|---|---|---|
| City outline, centre point | OpenStreetMap via Nominatim (`osmnx.geocode_to_gdf`, `osmnx.geocode`) | ODbL | 01 | Ingredient (any city) |
| Places: night activity, help, transport, offices and schools, parks | OpenStreetMap via Overpass (`osmnx.features_from_polygon`) | ODbL | 02 | Ingredient (any city) |
| Walking network | OpenStreetMap via Overpass (`osmnx.graph_from_polygon`, `network_type="walk"`) | ODbL | 03, 06 | Ingredient and routing (any city) |
| H3 hexagons | Uber H3 library (resolution 10) | Apache 2.0 (software) | 01–07 | Grid |
| Zone rosse streets | Prefettura di Milano, notice of the Comitato provinciale per l'ordine e la sicurezza pubblica of 18 March 2026, typed into `data/external/zone_rosse_milano_2026_03.csv` | Public notice | 07 | Check (Milan only) |
| Licensed bars and restaurants "in piano" (ds58) | Comune di Milano open data portal | CC BY 4.0 | 07 | Check (Milan only), downloaded by the script |
| Basemap tiles | OpenFreeMap ("liberty" style), OpenMapTiles schema, OpenStreetMap data | ODbL / CC BY | app | Background map |
| Address search | Nominatim (OpenStreetMap) | ODbL; light use only | app | Search box |

**Rule.** Data available for any city is an ingredient of the score; Milan-only data is only used to check it.

**Known limits.**
- No official crime data exists below the whole-city level in Italy, so the score uses proxies.
- OpenStreetMap is incomplete and unevenly so: about half of Milan's licensed bars and restaurants are mapped, fewer in the outskirts.
- Some tags are unreliable or misleading: `lit` (dropped), `nature_reserve` on Parco Agricolo Sud Milano (dropped).
- The zone rosse list is the March 2026 perimeter; a later renewal was reported, but its street list was not found. 27 of the 186 listed streets were not matched to OpenStreetMap names.
- The licence register may include businesses that have closed.
- Places that mark poorer areas rather than danger (betting shops, pawnbrokers, lottery outlets) are left out on purpose.
