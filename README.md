# Safe Night Walks: a Night-Safety Layer and Safest Walking Routes from OpenStreetMap

**Emma Mora**  
20875 Software Engineering · Bocconi University

---

## Overview

This repository holds the full pipeline and the web app. Given only a city name in [`config/config.yaml`](config/config.yaml), the pipeline downloads the city's outline, places and walking network from OpenStreetMap, describes each H3 hexagon by what is around it, turns that into a score from 0 (least safe) to 100 (safest), and prepares the files the map needs. The app routes between two clicks on the map, trading extra minutes for safer streets with a slider.

**What the score means.** "Safer than X% of the city's walkable hexagons": each hexagon is graded against the city's other hexagons with streets, from 35 place types with signed weights (restaurants +, nightclubs −, police +, train stations −, parks −, …).

**Key results (Milan).**
- 17,567 hexagons (12,177 in the Comune), 19,500 places and areas, a walking network of 158,077 segments (6,636 km).
- Example route, Duomo → far side of Parco Sempione: shortest 2.3 km through the park (average score 63, worst stretch 11); safest 3.1 km around it (+9.5 min, average 89). This route takes 0.05 s to compute (median 0.15 s across the city).
- Against the zone rosse (160 of 186 listed streets matched): the score rates them as *safer* than the rest of the city (median 78 vs 49, AUC 0.70); only Rogoredo is seen as unsafe. Among equally lively places the gap shrinks to AUC 0.57.
- Weights fitted to the zone rosse would turn restaurants, bars and the metro into signs of danger (the Duomo would score 1): the zone rosse follow crowds in five zones, and something OpenStreetMap cannot see in two (Rogoredo, Via Padova).
- OpenStreetMap has about half of the bars and restaurants licensed by the Comune (4,598 vs 9,163), and fewer in the outskirts (0.55 per licensed place within 2 km of the centre, 0.43 beyond 6 km). Using the register's categorised records instead (74% of them; the rest have no category) barely changes the score (rank correlation 0.94) or the zone rosse result (AUC 0.72).

For every design choice, threshold and number see [`technical_context.md`](technical_context.md). For data provenance and licences see [`data_statement.md`](data_statement.md).

---

## Screenshot

![The app: the example route from the Duomo to the far side of Parco Sempione](docs/figures/milan/app_screenshot.png)

The example route from the Duomo to the far side of Parco Sempione, with the detour slider at its default (λ = 3). Blue: the safer route around the park (3.1 km, 37 min, average score 89). Grey: the shortest route through the park (2.3 km, 28 min, average score 63, lowest stretch 11). The purple dashes mark the lowest-scored stretch of the selected route; the hexagons are the night-safety layer (red = less safe, light green = safer), and the card on the right is what hovering an area shows.

---

## Quick Start: the Map for Milan

Install once, then open the map.

### 1. Install

**Requirements:** Python 3.12, conda, an internet connection (map tiles; OpenStreetMap downloads when rebuilding).

Python 3.12 is required, not just recommended: on Python 3.14.1 `networkx` cannot be imported at all, and other versions install other package versions. `requirements.txt` pins the exact versions the tests were run with.

```bash
conda create -n swe-proj -c conda-forge --override-channels python=3.12 -y
conda activate swe-proj
pip install -r requirements.txt
```

### 2. Open the map

The Milan map files are included, so nothing has to be downloaded or computed:

```bash
python main_app.py
```

Open **http://127.0.0.1:8050**. If port 8050 is taken (it is also the default of Plotly Dash), use another one: `python main_app.py --port 8051`. Click the map once for the start and once for the destination, or type an address and press Enter; move "How much detour is OK" to trade minutes for safer streets. The **Night safety** chip shows or hides the layer; hovering an area shows its score and the reasons behind it.

---

## Repository Map

[`config/config.yaml`](config/config.yaml) is the single source of truth: city, grid, OpenStreetMap tags, score weights, paths. [`main_app.py`](main_app.py) runs the steps in order and opens the map.

### Pipeline (run once per city)

| Script | Description |
|---|---|
| `src/01_grid.py` | City outline from OpenStreetMap, 1 km buffer, H3 hexagons (resolution 10), `in_city` flag, city centre |
| `src/02_places.py` | Places by ingredient (night activity, help nearby, way home, empties at night, dark and isolated), unnamed places kept, duplicates merged |
| `src/03_streets.py` | Walking network; every street segment split between the hexagons it crosses (10 m steps) |
| `src/04_hex_features.py` | Per hexagon: neighbourhood counts (hexagon + 6 neighbours), distances to rare places, park shares, street metres |
| `src/05_score.py` | Percentiles within the city's walkable hexagons, signed weights per place type, score 0–100 |
| `src/06_prepare_app.py` | Danger per street segment; the files the map reads (`data/app/<city>/`) |
| `src/07_check_zone_rosse.py` | Milan only: score vs the Prefettura's zone rosse, OpenStreetMap vs the Comune's licence register |
| `experiments/zone_weights.py` | Experiment, not part of the pipeline: the weights that would make the score agree with the zone rosse (`python -m experiments.zone_weights`) |
| `experiments/licences_score.py` | Experiment, not part of the pipeline: the score with the Comune's licence register instead of OpenStreetMap for bars and restaurants (`python -m experiments.licences_score`) |
| `experiments/compare_maps.py` | The three scores of Milan side by side (`docs/figures/milan/experiments_three_maps.png`) |

### App (runs live)

| Path | Description |
|---|---|
| `src/router.py` | Snaps clicks to the network; shortest and safest route (cost = length × (1 + λ × danger)); route summary |
| `app/server.py` | Flask server: the page, `/api/route`, `/api/geocode`, the map files |
| `app/static/` | The page (MapLibre + free OpenStreetMap basemap), Google-Maps-like, with the night-safety add-on in purple |

### Data

| Path | Contents |
|---|---|
| `data/app/milan/` | Ready-made map files for Milan, so the app runs without the pipeline |
| `data/external/` | Milan-only check data: the zone rosse street list (with its source); the licence register is downloaded by step 07 |
| `data/raw/`, `data/processed/` | Downloads and step outputs (created by the pipeline, not included) |

### Documentation and tests

| Path | Contents |
|---|---|
| `technical_context.md` | Every design choice, threshold and number, step by step |
| `data_statement.md` | Data sources, licences and known limitations |
| `docs/figures/milan/` | Check figure of every step, and the screenshot of the app |
| `tests/` | 62 unit tests (`unittest`), no internet needed |

---

## Reproducing the Pipeline

```bash
# all 7 steps, then the map (first run ~20 min: OpenStreetMap downloads; later runs ~5 min from the cache)
python main_app.py --all

# only from one step on, e.g. after changing the weights in config/config.yaml
python main_app.py --from 05

# without opening the map
python main_app.py --all --no-map
```

`main_app.py` prints the plan with a time estimate per step, the progress after each step, and stops at the first failure. Each step can also run alone, always from the repository root:

```bash
python -m src.01_grid
python -m src.02_places
python -m src.03_streets
python -m src.04_hex_features
python -m src.05_score
python -m src.06_prepare_app
python -m src.07_check_zone_rosse
python -m app.server
```

Every step reads `config/config.yaml`, writes its files to `data/processed/<city>/` (step 06 to `data/app/<city>/`) and its check figure to `docs/figures/<city>/`.

---

## Another City

1. In `config/config.yaml`, set `project.city_name` to the city as OpenStreetMap knows it, e.g. `"Turin, Italy"`. The data folder follows the name (`turin`).
2. Optional: set `project.centre` (lat, lon of the main square) if OpenStreetMap's city point is off. It is 30 m from the Duomo in Milan and 450 m from Piazza Castello in Turin, but 2.4 km from the Hôtel de Ville in Paris.
3. Optional: adjust the tags (section 02) or the weights (section 05).
4. Run `python main_app.py --all`. Step 07 skips itself, since its data exist only for Milan. The map then opens on the new city.

To go back to Milan, set the name back: Milan's files are still there.

---

## Tests

```bash
python -m unittest discover -s tests -t .
```

62 tests on hand-made inputs (no internet): grid, place cleaning and duplicates, street splitting, neighbourhood counts and distances, score properties (more restaurants never lower a score, nightclubs never raise it), router (λ = 0 equals the plain shortest path; a slightly longer safe segment beats a short risky one between the same two crossings), server (15 malformed requests, unknown pages, wrong methods, missing map files, address searches that land outside the city, a busy port), the runner's cache check, street names that do not depend on run order, the zone-rosse name matching, and the licence-register download (an interrupted download leaves no file behind).

---

## Data

Map data © OpenStreetMap contributors, Open Database Licence (ODbL). Basemap © OpenFreeMap / OpenMapTiles. Milan checks: Prefettura di Milano (zone rosse notice), Comune di Milano open data (ds58, CC BY 4.0). Details in [`data_statement.md`](data_statement.md).

**Limits.** The score describes an area, not a time of night, and is not a guarantee of safety. It is built from what OpenStreetMap shows, which is incomplete and less complete in the outskirts, and it cannot see social conditions; places such as betting shops were left out on purpose, so that the map does not mark poor areas as dangerous.
