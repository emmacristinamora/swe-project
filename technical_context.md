# Technical context

Every design choice, threshold and number in the pipeline, with the reason behind it. Organised by step.
Settings live in `config/config.yaml`.
Numbers are for Milan, from the final runs.

---

## 01 · Grid (`src/01_grid.py`)

**Goal:** cover the city with hexagons and know which ones are inside the Comune.

| Choice | Value | Why | Rejected |
|---|---|---|---|
| City outline | OpenStreetMap, from `city_name` | Works for any city in the world with one line of config. For Milan it is relation 44915, 181.75 km², 99.70% overlap with the Comune's official GeoJSON (largest gap 114 m, 49 hexagons would change) | An official boundary file (ties the pipeline to one country) |
| Buffer | 1 km | Hexagons on the border need their neighbours and nearby places, otherwise the edge of the city looks emptier than it is (the bar just across the border is never downloaded). A neighbourhood is ~400 m across, so 1 km covers it with margin; it also lets routes cross the border | 5 km of the old pricing pipeline (38,647 hexagons, mostly fields); no buffer (edge effect) |
| Metres, not degrees | Metric CRS estimated from the outline (UTM; EPSG:32632 for Milan) | In Milan one degree of longitude is ~78 km and one of latitude ~111 km, so a buffer in degrees would be lopsided. Estimating the zone keeps the config city-independent | A fixed CRS in the config |
| Hexagon size | H3 resolution 10 | ~14,900 m², edge ~76 m, ~130 m across: about one block. Resolution 9 (~350 m across) would mix a lively street with the dark one behind it; resolution 11 (~50 m) leaves most cells empty and multiplies everything by 7. 84% of city hexagons contain some street. Same resolution as the old pipeline | 9, 11 |
| `in_city` | Hexagon centre inside the outline | It is the rule H3 itself uses to fill a shape, so no edge cases of our own (0 disagreements with a direct centre test) | Any overlap with the Comune |
| Folder name | Built from `city_name` ("Milan, Italy" → `milan`), `city_slug` only as an override | A new city can never overwrite another city's files by mistake | A hand-written slug that must be changed together with the name |

**Result:** 17,567 hexagons, 12,177 in the city, 5,390 in the buffer.
Note: the topic text says "~120 m"; measured, a hexagon is ~130 m across (the old notes used an edge length of 66 m, which is too small).

---

## 02 · Places (`src/02_places.py`)

**Goal:** download what a map can see that makes a street feel safe or unsafe to walk alone at night.

### Ingredients and tags

| Ingredient | Direction | Why | Tags | Rows |
|---|---|---|---|---|
| Night activity | safer | People and lit windows: eyes on the street | amenity bar, pub, restaurant, fast_food, nightclub, biergarten, cinema, theatre; shop convenience, kiosk; tourism hotel, hostel | 6,291 |
| Help nearby | safer | Somewhere to go if something happens | amenity police, fire_station, hospital, pharmacy | 665 |
| Way home | safer (see the caution under 05) | A way to leave | railway station, tram_stop; station subway; highway bus_stop | 3,837 |
| Empties at night | less safe | Busy by day, empty after 20:00 | office (any); amenity school, kindergarten, university, college; shop clothes, shoes, fashion | 4,514 |
| Dark and isolated | less safe | Large spaces with few people and little light | leisure park, garden, pitch; landuse cemetery (kept as areas) | 4,193 areas |

- **Cafés left out:** most close in the early evening.
- **Cemeteries added:** large, closed and dark at night.
- **`nature_reserve` removed:** in Milan, Parco Agricolo Sud Milano is tagged as one and covers 469 km² of farms, villages and roads; it made a quarter of the grid look like park. It is a protection status, not a park. Side effect: Parco Nord (also tagged as a 9 km² nature reserve) only counts through its inner park polygons.
- **Left out on purpose:** betting shops, pawnbrokers, lottery outlets. They mark poorer neighbourhoods, not dangerous ones (the SketchFactor criticism).
- **No "crowd risk" ingredient** for now.

### Cleaning

| Choice | Value | Why |
|---|---|---|
| osmnx call | `features_from_polygon(widened outline, tags)`, defaults | One query per ingredient; nothing tuned |
| Unnamed places | Kept | The old pricing code dropped them; a nameless kiosk still has its light on. Recovers 545 places and 3,675 unnamed areas |
| Buildings | Become their centre point (computed in metres) and count as places | A bar is a bar whether it is drawn as a dot or a building. A bug first kept them flagged as areas, which hid 1,029 places from step 04; fixed and covered by tests |
| Areas | Parks, gardens, pitches, cemeteries stay polygons; 70 drawn as single points are dropped | What matters for them is how much ground they cover |
| Place type | First configured key that matches, in config order | A metro station is both `railway=station` and `station=subway`; the result must not depend on column order |
| Duplicates | Same ingredient + type + lowercase name, closer than 20 m, merged into one (KD-tree + connected groups) | The same bar is sometimes mapped as a point and as a building. Unnamed places and areas are never merged (two nameless kiosks 10 m apart can be two kiosks). 467 merged, mostly bus stops with the same name on both sides of a road, which for a walker are one stop |
| Kept but unused | `opening_hours` (22% of night places), `lit` on places | Too sparse to rely on; stored for later |

---

## 03 · Streets (`src/03_streets.py`)

**Goal:** know where someone can walk, and how much street each hexagon has.

| Choice | Value | Why |
|---|---|---|
| Network | osmnx `graph_from_polygon(widened outline, network_type="walk")`, defaults | Every way a pedestrian may use: streets, footways, pedestrian squares, steps, park paths; motorways and ways closed to pedestrians or private are excluded |
| One edge per street | Undirected graph | Walking works both ways; storing both directions would count every metre twice |
| Splitting streets between hexagons | 10 m steps: a segment of length L gets n = ceil(L/10) equal steps; the middle of each step is looked up in H3 and carries L/n metres | A hexagon is ~130 m across, so a street crossing it gets ~13 steps; the error at a border is at most 5 m and the total is exact (6,636.3 km in, 6,636.3 km out) |
| Output | `03_street_hex.csv`: one row per (segment, hexagon) with the segment id `u, v, key` (its two intersections in the graph), metres, unlit flag | The same table gives street metres per hexagon (04) and danger per segment (06). The street name is in the graph and can be joined through `u, v, key` |
| `lit` tag | Kept in the network, **not used in the score** | Checked: famous central streets are correctly `lit=yes` (Via Monte Napoleone, Via Paolo Sarpi, Corso di Porta Ticinese, Ripa di Porta Ticinese), but the `lit=no` values near the centre include obvious errors (underground metro passages "Montenapoleone M3", "Dateo M4"; sidewalks of lit avenues such as Viale Sabotino). 64% of the 85 km tagged `no` are footways and 81% lie more than 4 km from the Duomo. Coverage is also uneven: 51% of street length within 2 km of the Duomo has a `lit` tag, 15% beyond 6 km. Unreliable as a measure of darkness |

**Result:** 107,103 intersections, 158,077 segments, 6,636 km; 1,925 city hexagons (16%) have no street (rail yards, fields): they stay grey and are left out of the comparison class.

---

## 04 · Hexagon features (`src/04_hex_features.py`)

**Goal:** describe each hexagon with numbers the score can compare. Places come in three kinds, so they become three kinds of numbers.

| Feature | Columns | How | Why |
|---|---|---|---|
| Counts in the neighbourhood | `n_<type>` (inside the hexagon), `ring_<type>` (hexagon + neighbours), for 22 common place types | Neighbours matrix A (17,567 × 17,567, 1 where two hexagons are neighbours or the same, stored sparse); ring = A × counts | A street feels safe because of what you can see and reach, not only what is inside a 130 m cell. The Duomo hexagon has 1 night-activity place (it is mostly the square), its neighbourhood 38. The ring also removes zeros: 81% of city hexagons have no night-activity place inside, 52% none in the neighbourhood |
| Neighbourhood size | `ring_k: 1` | 7 hexagons, ~400 m across, ~5 minutes on foot | `ring_k: 2` = 19 hexagons, ~650 m: blurs a lively street into the dead one two blocks away |
| Distances | `dist_police`, `dist_pharmacy`, `dist_hospital`, `dist_fire_station`, `dist_subway`, `dist_station` (train), `dist_tram_stop`, `dist_bus_stop` (metres) | KD-tree (nearest-point index) from each hexagon centre to the nearest place of that type, in metres | Rare places (103 police stations, 39 hospitals) would be 0 in almost every count and could not tell 300 m from 3 km |
| Area shares | `share_park`, `share_garden`, `share_pitch`, `share_cemetery` (0–1) | Areas repaired, merged (so a garden inside a park counts once), intersected with the hexagons they touch | What matters about a park is how much ground it covers |
| Streets | `street_m`, `unlit_m` | Sum of step 03 per hexagon | `street_m = 0` marks hexagons nobody walks through (grey). `unlit_m` is kept but not used (see 03) |

Note: places just outside the widened outline were not downloaded, so distances at the very edge of the buffer can be too long. City hexagons have at least 1 km of margin.

**Result:** 17,567 rows × 62 columns (22 count types, each inside the hexagon and in the neighbourhood; 8 distances; 4 area shares; street metres). Counted places = point places in the grid (15,280); street metres = step 03 total. Median distances in the city: police 792 m, pharmacy 367 m, hospital 1,349 m, fire station 2,708 m, metro 768 m, train station 1,441 m, tram stop 718 m, bus stop 166 m.

Example rows:

| Hexagon | street m | park share | night activity, neighbourhood | empties, neighbourhood | police m | metro m | train station m |
|---|---|---|---|---|---|---|---|
| Duomo | 905 | 0 | 38 | 23 | 353 | 107 | 1,268 |
| Darsena / Navigli | 1,141 | 0 | 36 | 9 | 456 | 535 | 1,088 |
| Centrale | 1,835 | 0 | 22 | 14 | 76 | 220 | 31 |
| Parco Sempione | 485 | 1.0 | 5 | 0 | 761 | 535 | 548 |
| Bovisa | 471 | 0 | 3 | 7 | 13 | 1,626 | 69 |
| Scalo Farini (rail yard) | 0 | 0 | 0 | 0 | 436 | 694 | 385 |

---

## 05 · Score (`src/05_score.py`)

**Goal:** one number per hexagon, from 0 (least safe) to 100 (safest): "safer than X% of the city's walkable hexagons".

| Choice | Value | Why | Rejected |
|---|---|---|---|
| Class (who is graded against whom) | City hexagons with some street (10,252 in Milan) | Grading on a curve needs a class; buffer hexagons and fields would fill the bottom of the scale. Every hexagon, buffer included, is graded against this class; no street = no score (grey, 3,386) | The whole grid |
| Unit of weighting | One signed weight per place type (35 types in the config; 34 in Milan, where no shop is tagged `fashion`) | Emma: types inside one ingredient behave differently (a club is not a restaurant) | One weight per ingredient |
| Per-type value | Neighbourhood count (23 common types, 22 present in Milan), closeness = minus the distance (8 rare types), area share (4 area types) | See 04 | |
| Grading each type | Percentile within the class, ties at the middle of their block | Puts counts, metres and shares on one scale; one extreme hexagon cannot squash the rest | min-max scaling |
| Centring | Each percentile minus 0.5 before weighting | An average presence adds nothing; fading a stop's weight then moves its effect towards neutral instead of lowering every outskirt hexagon | Weighting raw percentiles |
| Combination | raw = Σ weight × factor × (p − 0.5) / Σ |weight|, then score = percentile of raw within the class × 100 | Signed weights; the final percentile makes the number readable | |
| Way-home rings | Factor 1 for hexagons at most 4 H3 rings from the centre's hexagon (~0.5 km), then 4 / k (k = rings: 8 → 0.5, 40 ≈ 5 km → 0.1); applies to metro, tram and bus stops only | Emma: stops count fully around the centre, less in the outer rings. The 4 / k fall-off is an agent choice (smooth, no jumps). 61 city hexagons get the full weight | 1 km distance bands (first reading, corrected by Emma) |
| Centre | OpenStreetMap's city point, override `project.centre` | Milan 30 m from the Duomo, Bologna 10 m, Turin 450 m; Paris 2.4 km (hence the override). The middle of the outline is 0.7–1.4 km off | Middle of the outline |
| `lit` | Not used | Unreliable (see 03) | |

**Weights** (set by Emma; ±2 = strongest signals). Final set after the diagnosis below: fast food, convenience shops, kiosks, hostels → 0; police +1; train station −2; hotels split by stars (1–2★ −1, 3★ 0, 4–5★ +1, no stars 0; 441 of 486 hotels have a stars tag). The table shows the first version:

| Group | Types | Weight | Reason |
|---|---|---|---|
| Night activity | restaurant | +2 | Always a positive presence |
| | fast food, pub, bar, beer garden, cinema, theatre, convenience shop, kiosk, hotel, hostel | +1 | People and light; a bar among clubs nets out negative through the nightclub weight |
| | nightclub | −2 | Clubs near bars feel less safe than bars near restaurants |
| Help nearby | police | +2 | |
| | pharmacy, hospital, fire station | +1 | |
| Way home | metro, tram stop, bus stop | +1 × ring factor | A way to leave, worth less far from the centre |
| | train station | −1 | Big stations at night (Centrale, Rogoredo, Lampugnano) are not safe places; Centrale, Garibaldi and Rogoredo are zone rosse |
| Empties at night | office, school, kindergarten, university, college, clothes / shoe / fashion shop | −1 | Busy by day, empty after 20:00 |
| Dark and isolated | park, cemetery | −2 | Large, dark, empty at night |
| | garden, pitch | −1 | Smaller |

**Checks on the first version (superseded by the final results below):** range 0–100, class median 50 (true by construction, proves nothing). Known places: Duomo 94, Darsena/Navigli 100, Centrale 94, Parco Sempione 55, Bovisa 59, Scalo Farini grey. No pair of types has a rank correlation above 0.7 (no double counting). Weight sensitivity over 30 random sets (each weight ±1, sign kept): rank correlation median 0.968, lowest 0.937; at most 3.5% of hexagons move more than 20 points. Unit tests (still valid): ties, range, grey, more restaurants / closer police never lower a score, nightclubs / parks never raise it, ring factors, fading towards neutral.

**Diagnosis (Emma: Centrale and south of the Navigli are not safe):** Centrale and Rogoredo are pushed up by police (railway police posts at the stations: police are placed where problems are), fast food, kiosks and hotels; Via Gola and Conchetta by restaurants, police, pharmacies, pubs. A variant (fast food, convenience, kiosk, hotel, hostel → 0; police +1; train station −2) brings Centrale from 95 to 77 and Rogoredo from 90 to 77, but leaves Via Gola at 91 and drops Isola from 83 to 63. What makes those streets unsafe is mostly not in OpenStreetMap. Penalising the station areas directly was rejected because they are the zone rosse used as the check (circular).

**Final results (final weights):** Duomo 96, Darsena 99, Brera 94, Via Gola 91, Conchetta 88, Centrale 80, Rogoredo 77, Isola 63, Parco Sempione 41, Via Padova (Crespi) 40, Bovisa 20. Weight sensitivity: rank correlation median 0.927, lowest 0.808; worst set moves 29.6% of hexagons by more than 20 points, so exact ranks are approximate. Closeness to the centre was tested as an extra feature (+2, +4) and not added: it left Centrale at 95 and Via Gola at 94, and only strengthened the centrality bias.

**Known limits:** the score is largely urban centrality, since night activity, help and transport concentrate in the centre. Busy places score high even when they are zone rosse (Centrale 80): step 07 measures this tension. The weights were adjusted after looking at known places, some of them inside zone rosse (see the diagnosis), so step 07 is a consistency check, not an untouched hold-out test.

---

## 06 · Route and app (`src/06_prepare_app.py`, `src/router.py`, `app/`)

**Goal:** show the score on a map and suggest the safest walking route between two points.

| Choice | Value | Why |
|---|---|---|
| Danger of a segment | Length-weighted average of (1 − score/100) over the hexagons it crosses | A street 80% inside a dark park is mostly as dangerous as the park |
| Segments with no scored hexagon | Danger 1 (169 segments at the edge of the buffer) | Unknown streets should not look safe |
| Street names | All names of a segment kept, sorted (`names`, "\|"-separated); the first one shown on the map | osmnx merges the names of joined ways from a set, so their order changed between runs and step 07 found 158 or 159 streets depending on the run. Sorted, every run gives the same names |
| Route cost | length × (1 + λ × danger), λ from 0 to 8 on the slider (server accepts up to 10) | λ = 0 is the plain shortest route, the baseline; λ = 3 means a fully dark metre costs as much as 4 m of the safest street |
| Search | Bidirectional Dijkstra (networkx) on an undirected graph; when several segments join the same two intersections (a street and a footway side by side) all are kept, and each search takes the cheapest one for its λ | Keeping only the shorter one dropped the safer segment in 23 places in Milan at λ = 3. Exact; 0.05 s for the example route, median 0.15 s and at most 0.35 s over 40 random pairs across the city |
| Snapping | Nearest intersection within 300 m, on a flat local plane around the centre | Clicks off the network get a clear message |
| Route summary | metres, minutes at 5 km/h (83.3 m/min), length-weighted average score, lowest-scored stretch of at least 30 m | Average and worst both matter; tiny crossings would make "worst" noisy |
| Background map | MapLibre + OpenFreeMap "liberty" (OpenStreetMap data), no key | Free, graders can run it as is; Google Maps would need billing and a key |
| Look | Google Maps directions layout; the add-on is the only purple element | The add-on must be recognisable as an add-on on a familiar map |
| Hexagon layer | Under the street names; red (0) → orange → yellow → light green (100), opacity falling as the score rises | Emma: red = less safe, light green = safe; the map stays readable. Red–green is hard for colour-blind users; the dark-to-light ramp helps |
| Server | Flask on port 8050 (5000 is taken by macOS AirPlay), `--port` to change it; the port is checked before the network is loaded; reads only `data/app/<city>/` and checks that all five files are there; bad requests → JSON error with 400, unknown pages 404, wrong method 405, real crashes 500 | The app never runs the pipeline; no tracebacks for users. 8050 is also Plotly Dash's default, so it can be busy on a grader's computer; before the check, a busy port failed only after the network had loaded, with advice to change a port that could not be changed |
| Address search | Nominatim with ", <city>" added; an answer outside the city's bounding box (+0.01°, ~1 km, the buffer) is refused with a message | Adding the city name does not limit the search: in a review, 3 of 13 searches landed outside Milan ("Via Roma" 30 km away near Legnano, "Via Padova 10" 18 km east), and the route then failed with "18 km from the nearest street". A town inside a corner of the box can still pass |
| Environment | Python 3.12, exact versions pinned in `requirements.txt`; `main_app.py` explains a failed import instead of a traceback, and warns on another Python | A fresh install of the pinned set passes every test. On Python 3.14.1 `import networkx` fails for every networkx version; on Python 3.10 pip installs older packages (and on the newest macOS their SciPy would not load) |
| Page robustness | Typing in or clearing an address drops the old point and route; only the newest search of a field counts; a server that cannot be reached gives a message instead of a stuck "Finding routes…"; street names are shown as text, never as HTML; with the add-on off the route is labelled "Shortest" | Found by an external review of the app; each case is replayed against the page's real code |

**Known limits:** walking only; the score describes an area, not a time of night (opening hours are too sparse to use). The safer route balances minutes and score for the chosen λ; it is not the route with the highest possible score. Address search uses OpenStreetMap's Nominatim service, whose policy allows one request per second: fine for a demo, not for many users at once.

---

## 07 · Checks against Milan (`src/07_check_zone_rosse.py`)

**Goal:** check the score with Milan-only data, which by the project's rule is a check, never an ingredient.

| Choice | Value | Why |
|---|---|---|
| Zone list | Prefettura notice of 18 March 2026, typed into `data/external/zone_rosse_milano_2026_03.csv` (7 Milan zones, 186 streets + 4 areas) | The only official perimeter found; the September renewal's list was not found |
| Matching | Same street type (via = viale), listed words ⊆ OSM name, or same last word, or ≥ 0.85 similar; only within 1.5 km of the zone's centre | The notice shortens names ("Via Galvani" = Via Luigi Galvani) and has typos; the radius stops same-named streets elsewhere. A segment with several names matches through any of them. 160 of 186 found |
| Measure | AUC = P(zona-rossa hexagon scores higher than another class hexagon), Mann-Whitney test | One number, no assumption on the score's distribution; 0.5 = no difference, below 0.5 = the score agrees that zone rosse are less safe. The AUC is descriptive: neighbouring hexagons share neighbourhoods, while the test assumes independent samples, so its p-values are far too small and are not a significance test |
| Fair comparison | AUC again among the liveliest third of hexagons (night-activity neighbourhood counts) | Separates "busy" from "zona rossa" |
| OSM completeness | OSM bars, pubs, restaurants, fast food, beer gardens vs the Comune licence register ds58, per hexagon and by distance from the centre | If OSM misses places unevenly, the score is biased where it misses more |
| Register download | Downloaded when missing, to a `.part` file renamed only when complete; 60 s timeout per wait; an empty file is refused | Writing straight to the final name left a half-written file after an interruption, which every later run took for the register and failed to read |

**Results:** 505 zona-rossa hexagons in the class; median 78 vs 49 elsewhere, AUC 0.70; per zone Duomo 0.92, Colonne 0.89, Darsena e Navigli 0.77, Centrale 0.76, Garibaldi 0.71, Via Padova 0.68, Rogoredo 0.29. Among equally lively hexagons AUC 0.57. OSM has 4,598 food and drink places vs 9,163 licensed; ratio 0.55 within 2 km of the centre, 0.43 beyond 6 km; rank correlation per hexagon 0.52.

**Reading:** the score measures isolation (people, light, help nearby); the zone rosse mark where incidents and police attention concentrate, which is where people are. The two disagree everywhere except Rogoredo. OpenStreetMap is about half complete for bars and restaurants and less complete in the outskirts, which lowers outskirt scores.

---

## Experiment · Weights fitted to the zone rosse (`experiments/zone_weights.py`)

**Question:** which weights would make the score agree with the zone rosse? Reported, not adopted.

| Choice | Value | Why |
|---|---|---|
| Model | Logistic regression of "in a zona rossa" on the 34 centred place-type percentiles, balanced classes, L2 penalty 1 | Coefficients read directly as "goes with zone rosse"; balancing because zone rosse are ~5% of hexagons |
| Fitted weight | − coefficient, scaled to at most ±2 | Same scale as the chosen weights |
| Test | Leave one zone out: fit on six zones + half the ordinary hexagons, test on the seventh vs the other half | Avoids judging the fit on the hexagons it learnt from |

**Results:** fitted weights make restaurants, bars, hotels, theatres, cinemas, metro and convenience shops negative. Zone rosse then look unsafe (AUC 0.10), but the Duomo scores 1, Via Gola 1, Isola 2, Darsena 6, Brera 18, Bovisa 50. Held-out AUC: Colonne 0.96, Darsena e Navigli 0.91, Duomo 0.90, Garibaldi 0.89, Centrale 0.86, Via Padova 0.62, Rogoredo 0.51. The ordinary hexagons are split at random, so test hexagons can neighbour training ones: the held-out numbers are somewhat optimistic.

**Reading:** five zone rosse are busy central areas (incidents follow crowds) and two (Rogoredo, Via Padova) reflect problems OpenStreetMap does not show. Fitting the score to them would label the busiest, most watched streets as the most dangerous, so the chosen weights are kept.

---

## Experiment · Licence register instead of OSM for bars and restaurants (`experiments/licences_score.py`)

**Question:** does the more complete Comune register (ds58) change the score or the zone rosse result? Reported, not adopted.

| Choice | Value | Why |
|---|---|---|
| Category mapping | Keywords in priority order: restaurant (ristorante, trattoria, osteria, pizzeria) > fast food (tavole calde, fast food, self service) > pub (wine bar, birreria, pub, enoteca) > bar | The register gives several categories per business; one type each |
| Records without a category | 2,396 of the 9,166 located records (26%) have an empty category and are left out; 6,770 are used | Their type is unknown. The comparison is therefore with the categorised part of the register, not the whole register |
| Where | City hexagons use the register; buffer hexagons keep OSM | The register covers only the Comune |
| Everything else | Same weights, centre factor, nightclubs and other types from OSM | Isolates the effect of the data source |

**Results:** city counts OSM vs register: bars 614 vs 2,243, restaurants 2,930 vs 3,597, pubs 200 vs 490, fast food 850 vs 437. Rank correlation with the OSM score 0.94; 7.1% of hexagons move > 20 points; mean score by distance band changes by at most 2.7 points; zone rosse AUC 0.70 → 0.72. Centrale 77 → 89, Parco Sempione 41 → 9 (the experiments' Centrale point is in front of the station, one hexagon from the point used in step 05).

**Reading:** with the categorised part of the register, the zone rosse tension comes from what the score measures, not from OpenStreetMap's gaps; and because the score uses percentiles, OSM's thinner coverage of the outskirts barely shifts it. OSM is kept, so the pipeline still works for any city.

**Figure:** `docs/figures/milan/experiments_three_maps.png` (`experiments/compare_maps.py`) shows our score, the score fitted to the zone rosse and the score with the register side by side: the fitted one turns the whole centre red and the farmland green; ours and the register's are nearly the same.
