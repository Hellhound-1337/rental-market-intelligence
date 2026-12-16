# Rental Market Intelligence

A metro rent index, a housing policy benchmark and a nightly asking price can all describe the same place. They answer three different questions.

## Try the local example

From the repository root, use Python 3.12 and its standard library.

```sh
python3.12 -B f02.py serve --port 0
```

Open the local URL printed in the terminal. Compare dwelling types and geographies in the Statistics Canada examples. Check the unit and reporting period before switching to the fictional property study. HUD is a separate policy reference. None of these views supplies a current quote for a specific property. Stop the server with Ctrl+C.

## What the comparison shows

A retained, authorized Zillow Research file yielded 142 monthly ZORI observations for each of the Austin, Dallas and Houston metros. That test covered import behavior only. No fresh request was made. Raw Zillow records are excluded. Repeating the import requires an authorized file. A failed refresh should leave the last valid cache intact.

## Command-line check

```sh
python3.12 -B f02.py --self-test
```

The fictional asking-price checks report 10 passes. This command does not test provider refresh or market prediction.

[Entry point](f02.py) · [Private case study](https://app.notion.com/p/43298b9d180981a5b451ec0aecbca9d1)

## Sources and redistribution

Private review snapshot; no public distribution license is granted here.

Included references: [DATA-NOTICES.md](DATA-NOTICES.md).
