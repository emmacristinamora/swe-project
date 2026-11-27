# data/external

Milan-only data used by step 07 to check the score. Kept in git (small, hand-made or with its source recorded).

- `zone_rosse_milano_2026_03.csv`: streets of the seven Milan "zone a vigilanza rafforzata" (zone rosse), typed by hand from the Prefettura di Milano notice of 18 March 2026 ("Comitato Provinciale per l'ordine e la sicurezza pubblica 18/03/2026", prefettura.interno.gov.it), valid until 30 September 2026. The press reports a renewal on 9 September 2026 until 30 March 2027; its street list was not found, so this is the March perimeter. Rozzano and San Donato Milanese are left out (outside the Comune). `kind = area` marks entries that are not streets (a quarter, a park, the Colonne). Spelling as in the notice.
- `ds58_pubblici_esercizi_in_piano.geojson` (downloaded by step 07 if missing, not kept in git): Comune di Milano open data ds58, licensed bars and restaurants, CC BY 4.0.
