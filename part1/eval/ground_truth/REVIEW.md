# Ground-truth review checklist

`283_ex{1,2,3}.json` are **drafts**. They were seeded from the GPT-4o extraction and then checked by eye against the page images in `img/` (rendered from the PDFs, never from the PDF text layer). Each label stays a draft until a person signs it off. After that review, set `"reviewed": true` in `manifest.json`. Until then, `run_eval.py` refuses the labels, or runs with `--allow-draft` and marks every result **DRAFT**.

Labelling rules (the same as the extraction rules, so the eval measures extraction and not convention):
- Values are kept **as written**, including inconsistent dates, 10-digit IDs and 6-digit postal codes.
- Phone fields include the printed leading 0.
- Checkbox fields use the printed Hebrew label of the ticked box. `healthFundMember` is `""` when no fund is ticked.
- `signature` is text on the signature line. The printed ✘ is not a signature.

## Already confirmed by the user (2026-12-19, against the scans)
| Field | ex1 | ex2 | ex3 |
|---|---|---|---|
| idNumber | `8775245631` | `022456120` | `0334521567` |
| landlinePhone / mobilePhone | `""` / `0502474947` | `097656054` / `0554412742` | `0975423541` / `0502451645` |
| healthFundMember | `מאוחדת` | `כללית` | `""` |
| signature | `""` | `""` | `רועי` |
| formFillingDate | 25/01/2023 | 14/09/2006 | 20/05/1999 |
| formReceiptDateAtClinic | 02/02/1999 | 03/07/2001 | 30/06/1999 |

## Still to review (draft values checked by eye, not yet signed off)
For each form, check these against `img/283_exN_p1.png`:
- **Names**: lastName and firstName. Watch the spelling of rare names, e.g. טננהוים and יוחננוף.
- **dateOfBirth, dateOfInjury, timeOfInjury**: the box digits and the "בתאריך / בשעה" line.
- **Address block**: street, houseNumber, entrance, apartment, city, postalCode. ex2 entrance is empty on the form, so it's `""`.
- **jobType, accidentAddress, accidentDescription, injuredBodyPart**: free text. Check that the punctuation matches the form (ex1 and ex2 descriptions end with "."). The eval uses lenient matching for free text, but exact accuracy is reported too.
- **gender / accidentLocation**: ☒ זכר and ☒ במפעל on all three.
- **medicalInstitutionFields.natureOfAccident / medicalDiagnoses**: the boxes are empty on all three, so both are `""`.

## Data-quality findings (kept as written, flagged by validation)
- ex1: the clinic receipt date (02/02/1999) is before both the injury date and the filling date. The postal code has 6 digits.
- ex2: the clinic receipt date (03/07/2001) is before the injury date and the filling date. The ID fails the check digit.
- ex3: the postal code has 6 digits. The landline `0975423541` has 10 digits, which doesn't match any Israeli landline format. The filling date (20/05/1999) is **before** the receipt date (30/06/1999), which is the normal order. An earlier plan draft listed it as an inconsistency; that was wrong.
- ex1 and ex3: the ID has 10 digits (the ס״ב check-digit box merged into the run). It is kept as written.
