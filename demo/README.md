# Demo data

`generate.py` writes a **fictional** dataset so Sanguity can be developed, tested and shown without anyone's real
health records. The patient, providers, insurer, values and documents are all made up.

```sh
python3 -I demo/generate.py                    # writes www/data.json, www/settings.json, www/watch/daily.json, www/files/demo-report.pdf
python3 -I demo/generate.py --end 2026-11-14   # same data every time for a fixed end date
python3 -I demo/generate.py /tmp/big --end 2026-11-14 --big   # ten years of records, for the performance budgets
python3 -m http.server -d www 8000             # then open http://127.0.0.1:8000/
```

The output files are git-ignored. The script needs only the Python standard library.

## The story

Two years ending on `--end` (default: today):

| When | What happens | Shows up in |
|---|---|---|
| First 5 months | Routine check-ups and labs, all normal | Timeline, Trends |
| Month 5 | Fatigue and low hemoglobin, CT, biopsy, diagnosis, PET/CT, port placed | Timeline, Lab heatmap |
| Months 5–10 | Six 21-day treatment cycles; blood counts dip mid-cycle, liver tests rise in some cycles | Trends, Lab heatmap |
| Cycle 3 | Five-day hospital stay for fever with low counts, daily inpatient labs | Timeline, Costs |
| After treatment | Clear PET/CT, port removed, 8 weeks of physical therapy, follow-ups every 3 months | Timeline, Health |
| Throughout | Claims with a coinsurance cap and one denied claim, premiums and bill payments from a payments spreadsheet, two pharmacy copays from a Firefly III export (paid with an HSA card, each matched to its claim), a pharmacy purchase from an OFX download and an eye exam from a QIF file | Costs |
| From a month before diagnosis | Watch (steps, heart rate, HRV, sleep stages, workouts) and smart scale (weight, body fat) | Health |
| Throughout | Journal, own medication, plan years and bills, insurance card, follow-ups, records requests, the emergency card (with a section of its own) | Timeline, Meds, Costs, Profile, Overview |
| Throughout | Appeals of claims: the denied claim's (approved) and the last visit's (sent, its decision due this month) | Timeline (the claim's details) |
| Throughout | A dispute of the hospital stay's bill with its billing office (decided, partly approved) | Costs (Payments and bills) |
| The last visit and the next | Visit prep: Up next's Follow-up visit shows 2 to ask, and its drawer's Prepare for this visit holds two questions, a note, the journal's rash and a hemoglobin result that was out of range; Timeline's Office visit 40 days ago shows Visit prep: 1 asked, 1 not asked, the asked one with its follow-up, Repeat blood count | Overview, Timeline, Follow-ups |

## Adding demo data for a new page

1. Write it in `generate.py`'s "the profile's own" section, in the export's shape, without drawing from `R`.
2. A new export part needs no change in `server/demo.py`: `own_parts` passes data.json whole to `export.restore`.
3. A new profile setting goes in `demo-profile.json`.
4. Add its check to `tests/test_demo_data.py`. `test_every_part_is_filled` already fails for a new `export.PARTS`
   part the demo leaves empty.

## Ten years of records (`--big`)

`--big` adds eight more years before the story, so the app can be measured with records the size of a long-kept
one: a lab draw every two weeks or so with 47 tests in all (about 5,000 results), monthly visits, three prescriptions
filled every month for ten years, other care until there are 2,000 claims, 120 portal messages, 1,000 scanned
documents (a small fictional PDF each, in `files/big/`), premiums from the first month, and watch and scale data for
all ten years, with blood glucose (#181: a meter's readings for three years and 336 days of a CGM's daily summaries). `tests/test_performance.py` checks the [performance budgets](../docs/performance.md) on it. The
output without `--big` is unchanged.
