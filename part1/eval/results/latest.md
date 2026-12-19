# Part 1 evaluation (20261219-135850)

> **DRAFT**: the ground truth has not been reviewed yet, so these numbers are provisional.

5 documents (283_ex1, 283_ex2, 283_ex3, 283_ex1_jpg150, 283_ex1_jpg200_rot2) × 3 runs per model. Accuracy is computed on the 3 original forms, and robustness variants are reported per document. Lenient = exact, or a fuzzy ratio ≥ 90 for the four long free-text fields.

## Model comparison

| Metric | gpt-4o | gpt-4o-mini |
|---|---|---|
| Exact accuracy (%) | 100.0 | 97.1 |
| Lenient accuracy (%) | 100.0 | 97.1 |
| Run-to-run consistency (%) | 100.0 | 100.0 |
| LLM latency p50 (ms) | 2386 | 2479 |
| LLM latency p95 (ms) | 2856 | 2649 |
| OCR latency p50, uncached (ms) | n/a (cached) | n/a (cached) |
| Avg prompt / completion tokens | 5350 / 271 | 5350 / 271 |
| Est. cost per document (USD) | 0.01609 | 0.00097 |
| Checkbox pairing vs model disagreements | 3 | 3 |
| Checkbox groups left to the model (fallback) | 0 | 0 |
| Extraction errors flagged by validation (no ground truth needed) | 0/0 | 25/25 |
| Errors (missed / hallucinated / wrong) | 0 / 0 / 0 | 0 / 6 / 3 |

## Accuracy per document (lenient %)

| Document | gpt-4o | gpt-4o-mini |
|---|---|---|
| 283_ex1 | 100.0 | 94.3 |
| 283_ex2 | 100.0 | 97.1 |
| 283_ex3 | 100.0 | 100.0 |
| 283_ex1_jpg150 | 100.0 | 91.4 |
| 283_ex1_jpg200_rot2 | 100.0 | 93.3 |

## Accuracy per field (lenient %, original forms)

| Field | gpt-4o | gpt-4o-mini |
|---|---|---|
| `lastName` | 100.0 | 100.0 |
| `firstName` | 100.0 | 100.0 |
| `idNumber` | 100.0 | 100.0 |
| `gender` | 100.0 | 100.0 |
| `dateOfBirth.day` ⚠ | 100.0 | 66.7 |
| `dateOfBirth.month` | 100.0 | 100.0 |
| `dateOfBirth.year` | 100.0 | 100.0 |
| `address.street` | 100.0 | 100.0 |
| `address.houseNumber` | 100.0 | 100.0 |
| `address.entrance` | 100.0 | 100.0 |
| `address.apartment` | 100.0 | 100.0 |
| `address.city` | 100.0 | 100.0 |
| `address.postalCode` | 100.0 | 100.0 |
| `address.poBox` | 100.0 | 100.0 |
| `landlinePhone` | 100.0 | 100.0 |
| `mobilePhone` | 100.0 | 100.0 |
| `jobType` | 100.0 | 100.0 |
| `dateOfInjury.day` | 100.0 | 100.0 |
| `dateOfInjury.month` | 100.0 | 100.0 |
| `dateOfInjury.year` | 100.0 | 100.0 |
| `timeOfInjury` | 100.0 | 100.0 |
| `accidentLocation` | 100.0 | 100.0 |
| `accidentAddress` | 100.0 | 100.0 |
| `accidentDescription` | 100.0 | 100.0 |
| `injuredBodyPart` | 100.0 | 100.0 |
| `signature` ⚠ | 100.0 | 33.3 |
| `formFillingDate.day` | 100.0 | 100.0 |
| `formFillingDate.month` | 100.0 | 100.0 |
| `formFillingDate.year` | 100.0 | 100.0 |
| `formReceiptDateAtClinic.day` | 100.0 | 100.0 |
| `formReceiptDateAtClinic.month` | 100.0 | 100.0 |
| `formReceiptDateAtClinic.year` | 100.0 | 100.0 |
| `medicalInstitutionFields.healthFundMember` | 100.0 | 100.0 |
| `medicalInstitutionFields.natureOfAccident` | 100.0 | 100.0 |
| `medicalInstitutionFields.medicalDiagnoses` | 100.0 | 100.0 |

## Every miss

**gpt-4o**: 0 field errors

**gpt-4o-mini**: 25 field errors
- 283_ex1 run 1 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1 run 1 `signature` (hallucinated): expected ``, got `חתימהX`
- 283_ex1 run 2 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1 run 2 `signature` (hallucinated): expected ``, got `חתימהX`
- 283_ex1 run 3 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1 run 3 `signature` (hallucinated): expected ``, got `חתימהX`
- 283_ex2 run 1 `signature` (hallucinated): expected ``, got `שלמה הלוי`
- 283_ex2 run 2 `signature` (hallucinated): expected ``, got `שלמה הלוי`
- 283_ex2 run 3 `signature` (hallucinated): expected ``, got `שלמה הלוי`
- 283_ex1_jpg150 run 1 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg150 run 1 `dateOfBirth.month` (wrong): expected `02`, got `01`
- 283_ex1_jpg150 run 1 `signature` (hallucinated): expected ``, got `חתימה X`
- 283_ex1_jpg150 run 2 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg150 run 2 `dateOfBirth.month` (wrong): expected `02`, got `01`
- 283_ex1_jpg150 run 2 `signature` (hallucinated): expected ``, got `חתימה X`
- 283_ex1_jpg150 run 3 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg150 run 3 `dateOfBirth.month` (wrong): expected `02`, got `01`
- 283_ex1_jpg150 run 3 `signature` (hallucinated): expected ``, got `חתימה X`
- 283_ex1_jpg200_rot2 run 1 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg200_rot2 run 1 `dateOfBirth.month` (wrong): expected `02`, got `01`
- 283_ex1_jpg200_rot2 run 1 `signature` (hallucinated): expected ``, got `טננהוים יהודה`
- 283_ex1_jpg200_rot2 run 2 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg200_rot2 run 2 `signature` (hallucinated): expected ``, got `טננהוים יהודה`
- 283_ex1_jpg200_rot2 run 3 `dateOfBirth.day` (wrong): expected `02`, got `20`
- 283_ex1_jpg200_rot2 run 3 `signature` (hallucinated): expected ``, got `טננהוים יהודה`
