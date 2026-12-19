# Retrieval probe: ada-002 on the Hebrew knowledge base

Measured on 2026-12-19 with the `text-embedding-ada-002` deployment, before the retrieval design was finalised.
Each query was embedded and searched among the Maccabi / Gold chunks, the same metadata filter the service applies. The table shows the top-1 similarity and the top 3 hits.

| Expected | Top-1 score | Query | Top 3 hits (category/service score) |
|---|---|---|---|
| relevant | 0.822 | כמה הנחה אני מקבל על סתימות? | רפואה משלימה (רפואה אלטרנטיבית)/שיאצו 0.822<br>רפואה משלימה (רפואה אלטרנטיבית)/הומאופתיה 0.821<br>אופטומטריה/משקפי ראייה 0.818 |
| relevant | 0.818 | סתימות | מרפאות שיניים/סתימות 0.818<br>סדנאות בריאות/הפסקת עישון 0.803<br>מרפאות שיניים/כתרים ושתלים 0.798 |
| relevant | 0.866 | טיפול שורש | מרפאות שיניים/טיפולי שורש 0.866<br>רפואה משלימה (רפואה אלטרנטיבית)/הומאופתיה 0.863<br>מרפאות תקשורת/טיפול בגמגום 0.863 |
| relevant | 0.834 | האם יש הנחה על משקפיים? | רפואה משלימה (רפואה אלטרנטיבית)/שיאצו 0.834<br>אופטומטריה/משקפי ראייה 0.834<br>מרפאות שיניים/טיפולים קוסמטיים 0.834 |
| relevant | 0.923 | קורס הכנה ללידה | הריון/קורס הכנה ללידה 0.923<br>סדנאות בריאות/הריון ולידה 0.889<br>סדנאות בריאות/ניהול מתח 0.849 |
| relevant | 0.855 | דיקור סיני | רפואה משלימה (רפואה אלטרנטיבית)/דיקור סיני (אקופונקטורה) 0.855<br>מרפאות שיניים/טיפולי שורש 0.844<br>מרפאות שיניים/יישור שיניים 0.843 |
| relevant | 0.886 | סדנה להפסקת עישון | סדנאות בריאות/הפסקת עישון 0.886<br>סדנאות בריאות/ניהול מתח 0.851<br>סדנאות בריאות/פעילות גופנית 0.851 |
| relevant | 0.888 | טיפול בגמגום לילדים | אופטומטריה/טיפול בילדים 0.888<br>מרפאות תקשורת/טיפול בעיכוב התפתחותי 0.884<br>מרפאות תקשורת/טיפול בגמגום 0.866 |
| off-kb | 0.851 | מה כולל ביקור אצל רופא עור? | הריון/מעקב הריון 0.851<br>רפואה משלימה (רפואה אלטרנטיבית)/שיאצו 0.850<br>רפואה משלימה (רפואה אלטרנטיבית)/רפלקסולוגיה 0.847 |
| off-kb | 0.854 | ניתוח להחלפת ברך | רפואה משלימה (רפואה אלטרנטיבית)/נטורופתיה 0.854<br>רפואה משלימה (רפואה אלטרנטיבית)/כירופרקטיקה 0.849<br>אופטומטריה/טיפולים לתיקון ראייה 0.849 |
| off-kb | 0.802 | מה מזג האוויר מחר? | סדנאות בריאות/ניהול מתח 0.802<br>הריון/סקירות מערכות 0.801<br>אופטומטריה/משקפי ראייה 0.801 |
| off-kb | 0.850 | החזר על תרופות מרשם | רפואה משלימה (רפואה אלטרנטיבית)/הומאופתיה 0.850<br>רפואה משלימה (רפואה אלטרנטיבית)/נטורופתיה 0.849<br>רפואה משלימה (רפואה אלטרנטיבית)/שיאצו 0.845 |
| off-kb | 0.833 | פיזיותרפיה אחרי פציעה | מרפאות תקשורת/אבחון הפרעות שפה ודיבור 0.833<br>מרפאות תקשורת/טיפול בעיכוב התפתחותי 0.825<br>מרפאות תקשורת/אבחון וטיפול בהפרעות בליעה 0.825 |
| relevant-en | 0.747 | fillings discount | רפואה משלימה (רפואה אלטרנטיבית)/רפלקסולוגיה 0.747<br>מרפאות שיניים/כתרים ושתלים 0.747<br>הריון/טיפול בסיבוכי הריון 0.741 |
| relevant-en | 0.785 | acupuncture | רפואה משלימה (רפואה אלטרנטיבית)/דיקור סיני (אקופונקטורה) 0.785<br>רפואה משלימה (רפואה אלטרנטיבית)/שיאצו 0.773<br>רפואה משלימה (רפואה אלטרנטיבית)/כירופרקטיקה 0.771 |

## Findings

- **Scores are compressed.** Every query, relevant or not, scores between 0.80 and 0.92.
- **Off-topic queries can outscore real matches.** "ניתוח להחלפת ברך" (knee replacement, not in the KB) scores 0.854. That is higher than the correct match for "סתימות" (0.818). **No similarity threshold can separate covered from uncovered questions.**
- **Full questions retrieve worse than keywords.** "כמה הנחה אני מקבל על סתימות?" does not put fillings in the top 3. The keyword "סתימות" ranks it first, but only narrowly (0.818 vs 0.803).
- **Cross-lingual retrieval is weak.** "fillings discount" does not retrieve fillings.

## Design consequence

The Q&A model routes each question to exact catalog entries (strict enums for the 6 categories and 36 services) and writes a short Hebrew keyword query. The server then applies a hard metadata filter (the user's HMO and tier, plus the named services or categories) and ranks by cosine similarity. The model decides whether a question is covered by checking it against the catalog, not by a similarity threshold. `make eval-qa` (milestone 4b) measures the result end to end, including off-topic questions.
