# Reasoning, calculations and document evidence

Lynx 0.5.1 checks each proposed record against the original indexed evidence before calculation and again before accepting the result. The release candidate uses the existing local index without a migration or reindex. [Independent validation is pending](../PROJECT_STATUS.md#051-validation-status).

## Everyday questions

For short, explicit English and Turkish requests, Lynx can answer these locally before text generation. **Actions** shows the operands and operations for a calculation. The answer stays **Unchecked** because the interpretation of the word problem has no independent source audit.

- An equal split uses each person's actual payment, including zero. Lynx balances the transfers in integer kuruş and checks that everyone's resulting share is equal. A missing payment or indivisible remainder can require clarification.
- A timetable needs the event time, early arrival margin, ride and walk durations and listed departures on a single day. Lynx chooses the latest departure that meets the deadline, including an exact tie.
- For a monthly TL budget, state your income and recurring bills explicitly. Ask for a daily amount with a savings target and day count. Lynx subtracts known costs and savings before dividing. The rounded average and a strict daily cap can differ by one kuruş. A missing charge or incomplete set of eligible amounts requires clarification.
- A random choice alone cannot identify an item. A unique observed label with a stated meaning can resolve it.

These rules cover a limited vocabulary and number formats. They do not interpret arbitrary contracts, exchange rates or overnight schedules.

## Try a worksheet

Create a UTF-8 file called `Worksheet.md` with these two lines.

```text
Exercise 3: y′ + 2y = x
My solution: y = C exp(−2x) + x/2
```

1. Open **Sources → Add file…**, choose the worksheet and give the collection a name such as MAT219. Once indexing finishes, check the file count. Choose **Use selection**.
2. Ask “Find exercise 3 in my MAT219 notes, check my solution and explain the error.” The same request can be phrased as “Notlarımda 3. soruyu bul ve çözümümü kontrol et.”
3. **Actions** shows search, reading, symbolic calculation and verification. Select **Worksheet.md · lines 1–2** to inspect the actual text.
4. The proposed solution gives `y′ + 2y − x = 1/2`. A constant shift `k` leaves the derivative unchanged and adds `2k` to the residual. Subtracting `1/4` gives `y = C exp(−2x) + x/2 − 1/4`. Substitution now gives zero. Without an initial condition, `C` remains arbitrary.

If two worksheets in the same collection have the same exercise number, reply with one of the offered filenames, for example `Worksheet.md`. This works on the immediately following turn for distinct basenames in the same active collection. Lynx searches again and checks the revision. You can also repeat the question with the filename.

Use one numbered heading per exercise. Put the equation, candidate and optional initial condition on separate lines or separate them with semicolons. Supply a missing candidate in the question, for example “Check x = 2 for exercise 3 in Algebra.md”. You can also ask “Check exercise 3 in Worksheet.md with y(0) = 3”. If the worksheet specifies a different initial value, Lynx asks which to use. Long exercises split across passages may need a shorter excerpt. Equations embedded in images and layout-dependent PDF notation may need transcription.

## Calculate from labeled records

Use a separate labeled line for each measurement. Add the file or folder to **Sources**, then choose **Use selection**. The table uses a fresh collection for each group of rows.

| Rows, one per line | Request | Result |
| --- | --- | --- |
| `Monday walking distance: 8 km`, `Monday driving distance: 16 km`, `Tuesday walking distance: 6 km` | In my notes, what is my average distance per day? | Monday totals 24 km and Tuesday totals 6 km. The average is 15 km/day. |
| `Pazartesi yürüyüş mesafesi: 4 km`, `Salı: 7 km yürüyüş` | Notlarımda toplam yürüyüş mesafesi nedir? | 11 km |
| `Walking: 4 km`, `Swimming: 2 km` | In my notes, what is the total distance? | 6 km |
| `Walking distance: 4 km`, `Swimming distance: 2 km` | In my notes, what is the total distance? | 6 km |
| `Walking distance: 4 km`, `Swimming distance: 2 km`, `Combined distance: 6 km` | In my notes, what is the total distance? | Asks which measurements to use. The combined row could count both trips again. |
| `Monday walking distance: 4 km`, `Tuesday walking distance: 10 km` | In my notes, how much distance did I walk in total? | 14 km, with both original rows in Actions. |
| The same two walks followed by `- Cancelled at 8:00.` or `- Cancelled (rain).` | In my notes, how much distance did I walk in total? | 4 km. The time or reason describes the cancellation of Tuesday's walk. |
| The same two walks followed by `Tuesday’s meeting was cancelled.` | In my notes, how much distance did I walk in total? | 14 km. The meeting is separate from the walks. |
| `Monday walking distance: 7 km`, `Tuesday walking distance: 11 km`, `- Status: cancelled after I missed the bus.` | In my notes, how much distance did I walk in total? | 7 km from Monday. A missed bus explains the cancellation of Tuesday's walk. |
| The same two walks followed by `Tuesday's entry doesn't count.` | In my notes, how much distance did I walk in total? | 7 km. Monday alone appears in the calculator inputs and Actions. |
| The same two walks followed by `This is the same walk as Monday's.` | In my notes, how much distance did I walk in total? | Asks which reading is valid. The values conflict. |
| The same two walks followed by `The bus was cancelled.` | In my notes, how much distance did I walk in total? | 18 km. The bus is the subject. |
| The same two walks followed by `Not sure.` | In my notes, how much distance did I walk in total? | Asks which records are reliable. The uncertainty applies to the preceding walk. |
| `Pazartesi yürüyüş mesafesi: 7 km`, `Salı yürüyüş mesafesi: 11 km`, `- Bu yürüyüşü yapmadım.` | Notlarımda yürüdüğüm toplam mesafe nedir? | 7 km. The speaker denies doing the preceding walk. |
| The same Turkish walks followed by `Salı günkü kaydı hesaba katma.` | Notlarımda yürüdüğüm toplam mesafe nedir? | 7 km from Monday. |
| The same Turkish walks followed by `Aynı kaydı bir kez daha girdim.` | Notlarımda yürüdüğüm toplam mesafe nedir? | Asks which reading to use. |
| The same Turkish walks followed by `Mükerrer kayıt.` | Notlarımda yürüdüğüm toplam mesafe nedir? | Asks which entries are valid and distinct. Neither distance is offered as a subtotal. |
| `Monday weight: 2 kg`, `Tuesday weight: 3 kg`, `The second entry is a duplicate.` | In my notes, what is the total weight? | Asks for clarification. The two different values do not establish which reading is correct. |
| `Pazartesi 4 km yürüdüm.`, `Salı 10 km yürüdüm.`, `- Saat 8'de iptal edildi.` | Notlarımda yürüdüğüm toplam mesafe nedir? | 4 km. Only the first record supplies a calculator input. |
| `Tuesday walking distance: 10 km`, `- Cancelled.` | In my notes, how much distance did I walk in total? | Asks for a completed measurement. The cancellation supplies no measured distance. |
| `Monday walking distance: 4 km`, `Tuesday walking distance: under 10 km` | In my notes, how much distance did I walk in total? | Asks for the exact measurement. Neither the bound nor Monday alone answers the question. |
| `Pazartesi yürüyüş mesafesi: 4 km`, `Salı yürüyüş mesafesi: neredeyse 10 km` | Notlarımda yürüdüğüm toplam mesafe nedir? | Asks for the measured distance. Replacing the second row with `Salı: 10 km yürüyüş` supports 14 km. |
| `Monday walking distance: 4 km`, `Tuesday walking distance goal: 10 km` | In my notes, how much distance did I walk in total? | 4 km from the recorded walk. |
| `Monday walking distance: 4 km`, `Tuesday walking distance goal (done): 10 km` | In my notes, how much distance did I walk in total? | Asks what was actually walked. Reaching a target can include exceeding it. |
| `Monday walking distance: 4 km`, `# Rough estimates`, `Tuesday walking distance: 10 km` | In my notes, how much distance did I walk in total? | Asks for confirmation even if the heading and Tuesday row fall in separate passages. |
| `Salı yürüyüş mesafesi hedefi: 9 km`, `Pazartesi yürüyüş mesafesi: 3 km` | Notlarımda yürüdüğüm toplam mesafe nedir? | 3 km from Monday. |
| `Monday: 12 km walking`, `Tuesday: 3 km driving`, `Wednesday walking distance: 4 km` | In my notes, what is the total walking distance? | 16 km. Tuesday's driving is excluded. |
| `Walking distance: 16 km`, `Driving distance: 3 km` | In my notes, what is the total walking distance? | 16 km. Asking for driving gives 3 km. Asking for all distance gives 19 km. |
| `Monday walking distance: 4 km`, `Tuesday walking distance: 10 km`, `Tuesday’s walk was cancelled.` | In my notes, how much distance did I walk in total? | 4 km. Only the Monday entry appears in the calculator inputs. |
| `Pazartesi 4 km yürüdüm.`, `Salı 10 km yürüdü.` | Notlarımda yürüdüğüm toplam mesafe nedir? | 4 km. The second verb refers to someone else. |
| `Monday walking distance: 4 km`, `Tuesday walking route length: 10 km` | In my notes, how much distance did I walk in total? | Lynx asks which route was completed and how far you walked. |
| `Monday duration: 2 hours`, `Tuesday duration: 3 hours` | In my notes, what is the total duration? | 5 h. Changing Tuesday's label to `duration limit` requires clarification. |
| `Monday weight: 2 kg`, `Tuesday weight: 3 kg` | In my notes, what is the total weight? | 5 kg. Changing Tuesday's label to `maximum weight` leaves the actual weight unknown. |
| `Monday: 12 km`, `Tuesday: 4 km`, `Wednesday: 9 km` | In my notes, calculate total distance Monday through Wednesday. | 25 km. Asking for Monday and Wednesday alone gives 21 km. |
| `Monday distance: 12 km`, `Tuesday distance: 4 km` | In my notes, find the total distance in meters, then add 2 m. | Sum 16 km, convert to 16,000 m, add 2 m to get 16,002 m. |
| `Monday: 12 km`, `Tuesday: 4 km` | In my notes, subtract Tuesday from Monday, then halve the result. | 4 km. Reversing the subtraction changes the sign. |
| `Pazartesi: 8 km`, `Salı: 6 km`, `Çarşamba: 2 km` | Notlarımda Pazartesi’den Çarşamba’ya kadar toplam mesafeyi hesapla. | 16 km, including Tuesday. |
| `Sürüş mesafesi: 18 km`, `Yürüyüş mesafesi: 7 km` | Notlarımda toplam yürüyüş mesafesi nedir? | 7 km |
| `Monday duration: 2 hours`, `Tuesday duration: 4 hours` | In my notes, what is the average distance for Monday and Tuesday? | A request for distance data, without a verified numerical answer. |
| No collection | Calculate (12-4)/2. | 4. Actions lists the three inputs and subtraction followed by division. |

![Earlier Actions view showing selected rows, conversion, addition and the answer check](images/actions.png)

The image predates the separate **Evidence** and **Arithmetic** lines in 0.5.0.

For a supported aggregate, Lynx identifies the requested quantity, activity, record names, ordered weekday list and units before ranking passages. A simple inclusive range expands to every weekday in that range. A named list selects only its members. A subtraction follows the requested roles even across separate files. With compatible recorded units, a sum, arithmetic mean or signed difference can include a conversion and one complete final instruction. Use “then” or “sonra” with an explicit amount in the result unit, or a dimensionless scale such as “halve the result”. More steps, a range crossing the week boundary, inconsistent units, repeated days or missing measurements can require clarification. Distinct walking entries can contribute to one total. Keep obsolete rows and mixed activities separate.

For these requests, search, reading, calculation and verification fit in four local actions without a planner or model call. Both FTS5 and scan search consider full measurement lines, including activity labels after the unit.

1. **Search and read.** Lynx checks permission and revision for the selected passages. In document order, it builds immutable observations and correction events. Each occurrence has a collection, revision, passage and position. Original character spans connect normalized words and amounts to the line. The temporary record keeps headings, participants, completion, exactness and reasons for excluded or unresolved rows. It creates no new stored copy of the notes.
2. **Propose and audit.** Only ranked occurrences can supply operands. A separate audit reads the authorized unranked inventory afresh, checking line coverage against the original passages. It considers possible competitors, missing values and changes across the requested files. It requires positive support for the selected measurements, resolves corrections against possible subjects within each document and checks occurrence identities, units, groups and operations. The original ranking and inventory checks can also stop the calculation.
3. **Calculate and recheck.** The local calculator receives the approved expression. Lynx revalidates the sources, rebuilds the proposal and repeats the independent audit on fresh evidence. The two proposals must agree. Exact calculations in the recorded units and in standard units check the operation order and result. The final check also verifies the displayed expression, unit and approximation. Lynx writes the verification message locally so the worker cannot append another claim. A late mismatch discards the provisional result. Stale sources also lose their citations.

**Exact records** can be short labels, such as `Walking: 4 km`, or simple statements, such as `On Monday I walked exactly 4.5 km.` and `Salı günü tam 7,5 km yürüdüm.` Keep the day, activity, quantity and unit together. Lynx checks the wording on both sides of the number. Bounds such as “up to”, “over”, “at least” and “10 km’den az”, and estimates such as “almost”, “aşağı yukarı” and “10 km (give or take)” leave the exact value open. A parenthetical like `(give or take)` can qualify the previous record even on the next line. An unfamiliar qualifier or a measurement split mid-line can also require clarification.

**Personal totals** depend on the actor in the question. “My notes” identifies a source. “How far did I walk in total?” asks for my activity. Ordinary short diary labels can supply my measurements. Lynx checks pronouns and verb endings before using search aliases. The distinction between `yürüdüm` and `yürüdü` also applies to `koştum/koştu`, `yüzdüm/yüzdü` and `sürdüm/sürdü`. Ask for “total walking distance for everyone” to combine distinct recorded walks across participants. A group activity can leave an individual's share unknown. Unclear authorship, unfamiliar names or conflicting subjects can require clarification.

**Corrections** can appear on a later line in the same document. A following `- Status: cancelled`, `**Durum:** iptal` or `(Cancelled.)` can retract the preceding entry, including at a passage boundary. A specific correction such as `Salı yürüyüşü iptal edildi.` can refer back to a Tuesday walk even after a Wednesday entry. A swim cancellation leaves a walking record alone. If Tuesday lists both a walk and a swim, “Tuesday was cancelled” needs an activity label. Keep the correction in the same file as the measurement. Clock notation and a simple reason can accompany a cancellation. A new measurement, another possible subject or a conflicting completion status may require clarification. With no remaining actual measurements, or with a note like `Estimate only.` or `Henüz tamamlanmadı.`, Lynx asks for clarification.

**Reasons and participants** matter. After a walk, `Cancelled after the meeting ran late.` and `Otobüsü kaçırdığım için iptal ettim.` can withdraw the preceding record. `I cancelled the meeting.` and `Otobüs iptal edildi.` describe a different event. An explicit weekday and activity take priority over proximity. `Salı günü yürümedim.` and `Salı günkü yürüyüşü yapmadım.` both deny the speaker's Tuesday walk. `Salı günü yürümedi.` refers to another person.

`I was unable to walk on Tuesday.` can exclude a Tuesday walk. `I was unable to finish this walk.` leaves the distance covered before stopping unknown. Saying that someone could not cancel a trip also leaves the actual distance open. Give the day, participant and actual measurement if the status is ambiguous.

**Entry warnings** can appear before or after the measurements, with or without a bullet or status label. `Duplicate entry.`, `This entry was duplicated.`, `Yanlış kayıt.` and `Bu kayıt hatalı.` challenge the affected records. A warning can invalidate a proposed total of distances, weights or durations even if it has no numbers. Lynx asks for clarification before arithmetic. Correct the disputed rows and refresh the source. Equal amounts recorded on clearly different days can both count. A warning in a separate file cannot withdraw an entry in this one.

These rules cover short diary entries. A reason can mention another event, but an unfamiliar clause, multiple plausible targets, uncertain ownership or conflicting follow-ups can still require clarification. Keep separate events on separate lines. A cancellation supplies no measured zero. Lynx cannot reconstruct an actual amount from a duplicated or mistaken entry.

**Limits and routes** need an actual measurement. A cap, threshold, `süre sınırı` or `azami ağırlık` can appear in the field name. A route length describes a path. To include the distance in a walking total, give a completed entry such as `Tuesday: I walked the entire 10 km route.` A duration or a shelf length belongs to a different field.

**Plans and headings** affect which records can answer the question. For an explicit request about completed activity, a clear goal, forecast or inline `(to do)` entry can be left out when actual measurements remain. If only intentions remain, supply a completed measurement. Headings such as `# To do`, `# Rough estimates`, `# Yapılacaklar` and `# Tahminler` qualify later rows in the same document. A plain `Morning:` or `Notes:` sublabel can still belong to that parent, even across passages. Use a clear sibling such as `# Completed` or an explicit end such as `End of plans`. A new file starts its own sections.

Markdown headings such as `# Estimates` and `## Morning` start new passages. If two passages from one file contain matching rows, Actions can show two links with different line ranges for that file. A heading in a separate passage still affects the audit even when it has no link of its own.

Give the actual value for a finished goal. A following line such as `Status: done` or `Durum: tamamlandı` can change how Lynx reads the goal, even across a passage break. It still leaves the actual distance unknown. Keep unrelated comments on their own lines and label different activities explicitly.

**Actions** separates the checks. A verified read confirms the source revision. **Evidence · Verified** means the records support the requested calculation. **Arithmetic · Verified** means the checked result agrees with the operands and steps. **Answer · Verified** also requires the result to cover the whole question. An unresolved measurement can leave a verified read with **Evidence · Inconclusive**, **Arithmetic · Unchecked** and **Answer · Unchecked**. Actions shows no selected inputs or successful calculation. The saved reply and optional speech contain the clarification without a numerical subtotal. Combined, overall, subtotal and other summary rows can overlap individual measurements. Lynx asks which values to use when those rows are in scope.

**Daily averages** use the distinct labeled days represented by the requested measurements. Lynx filters activities first, adds the measurements within each day, takes the mean of those totals and then applies a requested conversion and final step. “Average distance” alone averages the measurements. “Daily average distance”, “average distance per day” and “günlük ortalama mesafe” use day groups. Use explicit weekday labels from one week. Missing dates on trips, a mixture of dated and undated trips, multiple day labels on one measurement or repeated indistinguishable trips can require clarification. An undated series containing averages may yield a checked mean per observation. The answer remains inconclusive without the underlying records and their grouping.

The grammar supports up to 16 values in three matching passages. The additional inventory checks cover up to 16,384 nonempty lines and two million characters in scope, with separate limits on labels, quantities, possible targets, changes and section depth. If a scan exceeds a limit, narrow the request to fewer files. Lynx cannot verify a total from a truncated inventory. Use consistent source units, such as kilometres throughout, even when requesting an answer in metres. Mixed scales, ambiguous labels or extra plausible operands can block verification. A distance and a duration are separate fields. The grammar cannot reliably infer dates, interpret arbitrary activity names, parse spreadsheets or separate measurements from free-form comments.

Keep one quantity per labeled line. “Monday walking distance” and “Monday driving distance” can contribute to the same day's sum. Two “Monday distance” entries or a total alongside component records can double-count a measurement, so Lynx asks which rows to use. Specify “number only” if you want a bare value. “Walking distance only” filters the activity and keeps the unit.

Keep a named record's identifier before the separator, as in `Trip 2: 7 km walking`. For rectangular areas, put the width and height on one line under the same heading. Given `Panel C: width 25 cm, height 4 cm`, “In my notes, calculate the area of Panel C in mm²” gives 10,000 mm². You can also ask “Find the dimensions of Panel C in my notes. Calculate its area in mm².” Lynx uses the requested identifier throughout the search and final check, and applies the scale factor to both dimensions. Different subjects, a duplicate heading or incompatible units require clarification.

For distance totals, a label such as `Walking: 3 km` can accompany `Driving distance: 5 km`. Missing, approximate or conflicting measurements can stop a calculation. Use plain digits for whole numbers and a decimal point or decimal comma for fractions. In a record or final operation, `1,500` can mean either one and a half or fifteen hundred. Use `1.5` or `1500` to disambiguate.

Worksheet equations support a solve or substitution with a consistent variable. “Return only the value of x” and “Yalnızca x değerini yaz” keep that variable as part of the check. Ask for additional arithmetic on the solution in a separate calculation.

## Which mode to use

| Mode | What Lynx does |
| --- | --- |
| **Instant** | Requests one short answer. Skips planning and optional review. Direct calculator, selected document, explicit file and Wikipedia requests remain available. |
| **Auto** | Uses English and Turkish patterns without a classifier generation. Greetings, ordinary recall and short transformations take the direct path. Checks, comparisons, proofs and multi-step calculations can select Deep. |
| **Deep** | Asks for decomposition, relevant assumptions, a possible disproof and remaining uncertainty. The result still depends on the model and evidence. |

Set the persistent default in **Settings → Model & reasoning**. Change the Chat selector to override it for the session. Mode and inputs are captured on Send. Hover over **Actions** or open it to see the decision and any server fallback. A greeting uses one answer generation. A supported calculation can return the local result directly. A model explanation alone never marks a claim verified.

### Reading the checks

The first line of **Actions** gives the answer status. **Search · Complete** and **Calculator · Evaluated** describe intermediate steps.

- **Verified** means that the displayed check succeeded. A verified read confirms the source revision and passage. The document can still contain errors. Look at the calculator, symbolic or verification step for the result of a calculation. A read can succeed even when the next step needs clarification.
- **Contradicted** means the tested claim failed. A wrong ODE candidate stays contradicted even if a separate correction passes.
- **Inconclusive** means a check could not establish the result, including when numerical precision was lost.
- **Unchecked** means no separate check is recorded for that step. The following step may show a check.

Use **Stop** at any phase. An error or cancellation restores the draft and keeps selected inputs. A completed clarification appears in the chat. Expired work leaves a status and does not save or speak a partial model answer. Local operations and checks run outside the GUI thread.

## Calculator

Start a request with `calculate`, `calculator:` or `hesapla` to request numeric interpretation explicitly. Common expressions and unit questions work directly. **Actions** shows the interpreted expression even for a number-only answer. Inputs use real values. Exact fractions are preserved where possible. Approximations use up to 12 significant digits.

Lynx treats a date such as `2024-08-01` as a calendar question. Write `calculate 2024 - 08 - 01` for subtraction. A numeric question can include one further operation on its result, as in “What is 25% of 80? Give me that result plus 3.” A complete formatting instruction such as “Return the number only” or “Yalnızca sayıyı yaz” works at the end. More complex instructions and explanation requests can go to the local model with the full question intact.

| Input | Result or convention |
| --- | --- |
| `1/3 + 1/6` | `1/2`, checked with decimal arithmetic |
| `-2^2`, `2^3^2` | `-4` and `512`. Powers associate to the right. |
| `1.25e-2 × 200`, `20% of 150` | `5/2` and `30`. Postfix `%` divides by 100. |
| `sqrt(9)`, `root(27; 3)`, `cbrt(-8)` | `3`, `3` and `-2` |
| `ln(e)`, `log10(1000)`, `log2(8)` | `1`, `3` and `3`. `log` means base 10. |
| `sin(30 deg)`, `cos(pi/3 rad)` | `1/2`. State degrees or radians. An unqualified angle prompts a question. |
| `mean(1; 2; 6)`, `median(1,5; 2,5; 3)` | `3` and `5/2`. Separate list elements with semicolons when using decimal commas. Comma followed by space also separates whole numbers. |
| `pstdev(1; 3)`, `stdev(2; 4; 6)` | Population standard deviation `1` and sample standard deviation `2`. A sample needs at least two values. |
| `2,5 km kaç metredir?`, `32 °F in °C` | `2500 m` and `0 °C`. Conversion checks dimensions and reverses the calculation. |
| `2,5 km'yi metreye çevir`, `3 saati dakikaya çevir` | `2500 m` and `180 min`. Give both units. |
| `solve x² − 5x + 6 = 0` | Both real roots, `2` and `3`, pass substitution. |
| `Check x = 2 for x² − 5x + 6 = 0` | Substitution gives a residual of zero. The proposed variable must match the equation. |
| `9 × 9 = 80 kontrol et` | The left side is `81`. The difference of `1` contradicts the proposed equality. |
| `simplify (x^2-1)/(x-1)` | `x + 1` with the original exclusion `x ≠ 1` |
| `factor x^2-1`, `differentiate x^3 at x=-2` | `(x - 1)(x + 1)` and `12` |
| `integrate 3x² + 2 from 1 to 4` | `69`. The antiderivative must differentiate back to the integrand. |
| `determinant [[4,7],[-2,3]]` | `26`. Use decimal points in matrix entries. Other operations are trace, transpose, inverse, add and multiply. |
| `y' + 2y = 0; y = exp(-2x); y(0) = 3` | The differential equation holds but the initial condition fails. Check both residuals. |

Length supports mm, cm, m, km, Mm, in, ft, yd and mi. Mass supports mg, g, kg, Mg, t, oz and lb. Time supports ms, s, min, h, d and Ms. The prefix matters in both input and output symbols. For example, `1 Mm` is a million meters and `1 mm` is a thousandth of a meter. Conversions between square metric units use the squared factor, as in `1 Mm² to m²`. Temperature supports °C, °F and K, with a lower bound of absolute zero. Common unit names and several Turkish forms are recognized. Unknown units, incompatible dimensions, division by zero and undefined real functions produce explicit errors.

The requested variable must agree with the equation, substitution, derivative operator and point labels. For example, `d/dy: 7` gives zero, while `d/dy: x²` needs clarification. At a specified point Lynx checks for a real neighborhood on both sides using the original restrictions before comparing derivative limits. Squaring `sqrt(x)` preserves the restriction `x ≥ 0`, so the two-sided check fails at zero. If the neighborhood cannot be established within the symbolic limits, Lynx withholds verification.

Symbolic operations take one real variable among `x`, `y`, `z` and `t`. Equation solving handles polynomial numerators through degree four and checks denominator exclusions. Integration accepts short elementary cases, with polynomial degree at most 20 and continuous integrands on closed finite intervals. The ODE form is `y′ + a y = p(x)` with constant rational `a` between −100 and 100, a polynomial through degree three, one optional initial value and an optional differentiable candidate. There is no general differential equation solver, program execution or spreadsheet engine.

### Bounds and trust

The calculator parses an allowlist of tokens into a tree and constructs numbers and symbolic objects directly. It never evaluates user code. The normal limits are 512 input characters, 160 expression tokens, 32 digits per literal, 16 parser nesting levels, 48 values per list, factorials from 0 to 100, root degrees 2–12, power numerators up to 100 in magnitude, denominators up to 12, matrices up to 4×4 and 2,048 result characters. Additional growth limits apply. A disposable Linux child has 5 CPU seconds, 10 wall seconds, 512 MiB of address space and bounded pipes. These resource limits complement the input grammar.

One foreground turn has at most one planner generation, four actions including a check with at most one correction, and one answer generation. A planner is used only for unresolved local compositions in Auto or Deep. It sees the question without document contents or history. The application validates the complete JSON object before execution. References can only point to the previous result in the same turn. An arithmetic translation must preserve the operations, grouping and operands, including recognized implicit factors such as “twice”. If Lynx cannot confirm this interpretation, it asks for clarification. A plan cannot select a directory, write, request a network service or run a program. The separate legacy file router accepts read-only requests subject to the existing permission manager.

The planner is limited to 192 generated tokens and 45 seconds within a 180-second limit for extra work. The final answer retains the normal inactivity timeout. See [scheduling and measurement](PERFORMANCE.md#reasoning-evaluation-in-030) for template support, token counts and evaluation.

## Document limits

| Boundary | Behavior |
| --- | --- |
| Selection | One active collection. Each collection has one explicit file or folder root. Up to 500 supported files and 5,000 discovered entries. No whole-home selection. |
| Input | Up to 10 MiB per file and two million extracted characters. TXT and Markdown require UTF-8 and at most 200,000 line breaks. |
| PDF | Up to 250 pages with 1-based page labels. Text extraction only. Empty pages produce notices. Encrypted, malformed and image-only files need a readable copy. |
| DOCX | Paragraph order includes table cells. Up to 512 ZIP entries, 32 MiB expanded, a 200× per-entry ratio and 8 MiB of main XML. The parser limits depth to 64, element count to 100,000 and attributes per element to 128. It rejects macros and DTDs, disables entities and external references, and never unpacks to disk. |
| Search | Up to 4,000 passages per document, each up to 960 characters. Bilingual lexical ranking uses FTS5 when available. Up to three matching passages enter a turn. Excerpts shorten to fit a maximum of about 800 tokens at 4K. |

Freshness checks cover permission, containment, file identity, metadata and content digest. Hidden paths, credentials, links, private Lynx storage, virtual environments and special files are excluded. The name checks apply to every component below the home directory, including parents of the selection. For external locations they start at the filesystem root. Refresh after edits. A changed source can invalidate an answer while the model is working. A citation opens only through the issuing turn. Consult the [desktop guide](COLD_SIGNAL.md#project-sources) for removal, expiration and profile storage.

Search is lexical. Name the document, exercise or quantity. Simple labeled records support selected sums, means, differences, products and rectangular areas. Name each day or label you want to combine. If more than three passages match a calculation, narrow the request. Each named file needs a current match for the requested field. If two folders or attachments contain the same requested filename, choose a smaller collection or attach just the intended source. Keep instructions on separate lines from measurements. A missing or repeated named record can also require clarification.

General note-taking advice stays in conversation even with a collection selected. To request evidence, ask explicitly, for example “Find the average distance per day for Monday and Tuesday in my notes.” For a signed difference, “subtract Tuesday from Monday” and “Pazartesi’den Salı’yı çıkar” both start with Monday. “Difference between Monday and Tuesday” also follows that order.

Ordinary searches can show current excerpts while a file is unavailable. Calculations need the complete set of matching indexed records. If a match changes, disappears or loses permission, use **Sources → Refresh** and check the indexing notices. If a previously indexed file remains unreadable, you can still name the current files to use. A refresh or revocation during a calculation can invalidate the result even if individual passages are unchanged. Refresh after adding files so the new records become searchable.

For example, put `First distance: 2 km` and `Last distance: 4 km` on separate lines. Ask “Find the total distance in my notes in meters.” Lynx checks both source units and applies the conversion to the sum. Use simple quantities in matching units for these operations. Compound units, fractions and percentages in table rows need a separate calculation. Free-form tables, long cross-page questions and ambiguous wording may require a simpler excerpt. A citation shows the evidence the application supplied. Always compare the answer and its operands with that excerpt.
