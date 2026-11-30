# Initial dataset: Iranian Churn

MF-009 selects the **Iranian Churn** dataset from the UCI Machine Learning
Repository for the project's first tabular classification example. The data
comes from an Iranian telecommunications company. The repository describes
3,150 customer records, 13 input features, one churn target, and no missing
values in the published dataset. These are source-reported facts; later data
loading work should still inspect the local file before relying on them.

## Source and license

- Dataset: [Iranian Churn Dataset, UCI Machine Learning Repository](https://archive.ics.uci.edu/dataset/563/iranian%2Bchurn%2Bdataset)
- DOI: [10.24432/C5JW3Z](https://doi.org/10.24432/C5JW3Z)
- License: **CC BY 4.0**. The license permits sharing and adaptation, including
  for commercial purposes, provided appropriate credit is given, a link to the
  license is supplied, and changes are indicated.
- Attribution to retain with any redistributed copy: *Iranian Churn Dataset,
  UCI Machine Learning Repository, DOI: 10.24432/C5JW3Z; licensed under
  CC BY 4.0.*

Do not commit a downloaded data file unless a later story explicitly requires
it. Keep the source, license, and attribution with the data wherever it is
stored or redistributed.

## Prediction target and inputs

The prediction target is **`Churn`**, a binary label: `1` means the customer
churned and `0` means the customer did not churn. The 13 input fields are:

| Source field | Meaning |
| --- | --- |
| `Call Failure` | Number of call failures. |
| `Complains` | Whether the customer complained (`0` no, `1` yes). |
| `Subscription Length` | Subscription length in months. |
| `Charge Amount` | Charge category, from `0` (lowest) upward. The source describes `0`–`9`, but the published CSV also contains `10` (7 rows), so validation accepts `0`–`10`. |
| `Seconds of Use` | Total call-use duration in seconds. |
| `Frequency of use` | Number of calls made. |
| `Frequency of SMS` | Number of SMS messages sent. |
| `Distinct Called Numbers` | Number of distinct numbers called. |
| `Age Group` | Age category, coded from `1` (younger) through `5` (older). |
| `Tariff Plan` | Plan code: `1` pay-as-you-go, `2` contractual. |
| `Status` | Account status code: `1` active, `2` non-active. |
| `Age` | Integer field labeled `Age` by the source; the dataset record does not define its units or coding further. |
| `Customer Value` | Customer value measure, as named by the source. |

The source says the feature values summarize the first nine months and the
churn label is measured at the end of month twelve, with a three-month gap.
This timing should be preserved when describing the data and its limitations.
Because the records do not provide a per-customer event date for splitting,
the initial experiment holds out a **stratified random 20% test split** with
random seed **42**, then carves a stratified **20% validation split** (of the
full dataset) from the remainder, giving 60/20/20 train/validation/test. The
test rows are chosen first, so changing `validation_size` never changes them.
MF-011 implements this policy in `mlops_platform.preprocessing`.

## Getting the file

Run `make data` (or `python scripts/download_dataset.py`) to download the
CSV into `examples/data/iranian_churn.csv`, the path used by
`examples/mlops.yaml`. The script verifies the file's SHA256
(`90d5fb6b…f7dbe1`). The `data/` folders are gitignored so the dataset is not
redistributed from this repository.

Observations from inspecting the published file (3,150 rows):

- Some header names contain double spaces (`Call  Failure`,
  `Subscription  Length`, `Charge  Amount`). Validation and loading normalize
  whitespace in column names, so configs use the single-spaced names above.
- `Charge Amount` reaches `10`, one above the documented range.
- 300 rows are exact duplicates of another row. They are kept, because the
  source does not say whether they are distinct customers, but identical
  rows can fall on both sides of a split and slightly inflate held-out scores.

## Limitations

This is data from one Iranian telecom provider, so model results may not
generalize to other providers, countries, or time periods. The source's field
definitions for `Age` and `Customer Value` are limited, so these fields should
not be given a more specific interpretation without additional evidence.
