# Rental Market Intelligence

Compare comparable rental indicators and provider assumptions without passing scenario estimates off as market observations.

## Run locally

Use Python 3.12 and the standard library. Run from this directory. 

    python3.12 -B f02.py serve --port 0

Open the printed loopback URL and stop with Ctrl+C.

## Demonstration

Compare Statistics Canada and fictional studies separately. Zillow raw data is not distributed. No estimate is a property-level quote.

## Match the measure before matching the geography

The market view keeps source series and their definitions attached to every comparison: a Statistics Canada indicator, a HUD policy reference and a Zillow metro index are not interchangeable even when dates overlap. The fictional property study has a separate path and does not turn provider data into a live rental quote. An optional provider file must satisfy its format and provenance checks before release into the comparison; a malformed refresh is not a replacement for the last good cache.

An authorized retained Zillow Research file reproduced 142 monthly ZORI observations per Austin, Dallas and Houston metro. No fresh request was performed and the raw rows are not shipped. That supports reproducible import only, not predictive performance or current property valuation. A realistic extension would hold out geography and reporting vintages, preserve provider revisions, and declare the measure and eligible comparison before calculating change.

**Reproduce:** From the Python 3.12 repository root run `python3.12 -B f02.py serve --port 0`. Compare the bundled Statistics Canada geography and dwelling examples and the distinct fictional property view; inspect the definitions before comparison. The HUD reference is a separate policy measure, and optional Zillow reproduction requires an authorized source file. Stop with Ctrl+C.

## Checkout map

- [f02.py](f02.py)

## Visual evidence

No screenshot is bundled with this review snapshot. The professional case study retains the existing labeled visual evidence.

[Professional case study: decisions, findings and limits](https://app.notion.com/p/43298b9d180981a5b451ec0aecbca9d1)

## Sources and redistribution

Private review snapshot; no public distribution license is granted here.

Included references: [DATA-NOTICES.md](DATA-NOTICES.md).
