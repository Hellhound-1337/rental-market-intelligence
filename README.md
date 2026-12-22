# Rental Market Intelligence

A market observation and a provider's assumption should not share the same label. Compare comparable rental indicators while keeping modeled scenarios visibly separate.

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

## Case study

[Portfolio case index](https://opposite-pudding-f4d.notion.site/Will-Patel-Projects-Life-Selected-Cases-43d98b9d1809817ba545c5c5d28013b0)

## Sources and redistribution

Portfolio demonstration. Copyright remains with the author; no public reuse license has been granted. See source notices for third-party data.

Included references: [DATA-NOTICES.md](DATA-NOTICES.md).
