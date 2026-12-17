# Bokhyllan · aktuell status

Gäller fast, stående bokhylla med infälld rygg, GN 970-vinklar och valfria
J95-luckor i en 700 mm hög underskåpsrad. Paketet använder `shelving-workshop-review.v27`.
Äldre steg finns i [historiken](BOOKCASE_DELIVERY_HISTORY.md).

| Nivå | Läge |
| --- | --- |
| Granskningspaket | Kan skapas och hämtas av kunden. |
| Betalt prov av ett fack | Väntar på besluten nedan. |
| Verkstadsritningar och order | Spärrade. Registret över fysiska prov är tomt. |

`physical_cutting_authorized` är alltid `false`.

## Beslut som behövs före ett betalt prov

1. **Luckornas konstruktion.** En lucka i massiv valnöt rör sig i hela sin bredd.
   Tabellen visar gränsen vid 2 mm fri springa före avdrag för mätosäkerhet.

   | Luckbredd | Rörelse per procentenhet | Högsta ökning |
   | ---: | ---: | ---: |
   | 586 mm (sju fack) | 1,61 mm | 1,1 procentenheter |
   | 688 mm (sex fack) | 1,89 mm | 0,9 procentenheter |
   | 800 mm (gångjärnets gräns) | 2,19 mm | 0,8 procentenheter |

   Beräkningen använder den tangentiella koefficienten 0,00274 och drar av
   0,10 mm vardera för luckbredd och motkant. Modellen gäller inom 6–14 % fuktkvot
   enligt [USDA Wood Handbook, tabell 13–5](https://research.fs.usda.gov/download/treesearch/37419.pdf).
   Inpassning och bruk ska rymmas i provintervallet med hänsyn till mätosäkerhet.
   Välj formstabil lucka, smalare luckor eller ändrad springa om marginalen saknas.
   Ett nytt luckmaterial kräver också prov av gångjärnets skruvfäste.
2. **Vinkelkrav.** 93° är gångjärnets katalogvinkel, utan angiven tolerans. Ange den
   vinkel som användningen kräver i provspecifikationen, med källa. Utan ett sådant krav
   gäller 93° efter avdrag för mätosäkerhet.
3. **Kapmån och råämnen.** Verkstaden anger kapmån per kant. Toppens och mellanbottnens
   färdiga längd är 4254 mm för sex fack i hela millimeter. Ämnet måste vara längre än så.

## Mått och beredning i v27

- I vinkelprovet kortas hyllplanen ytterligare 3 mm och avrundas nedåt till hel mm.
  Instoppningsmånen är fortsatt 0,35 mm. Spår och R3 följer hyllans nya bakkant.
  Appen kräver minst 3 mm oskadat trä till ryggspåret efter modellens toleranser.
  Detta är en intern provgräns. Mät båda hörnen per sida mot beräknat minimimått
  i `inspection/sparkanter.csv` och kontrollera utfallet i verkligt virke.
- Noll spel mot en befintlig list stoppar beredningen även utan rörelse mot väggen.
  Platsalternativet föreslår 4 mm planeringsmån där listen bestämmer avståndet.
  Vid 280 mm djup, 20 mm list, 4 mm marginal och 6 mm infälld rygg ger det
  256 mm stomdjup och 230 mm hylldjup. Kontrollmät efter flyttat referensläge.
- För bokhyllor med vinkel- eller J95-prov anger DXF lagret per bearbetning och djup.
  `DRILL_Z12.5MM`, `DRILL_Z15MM` och `DRILL_THRU` skiljer hålen åt.
  `RELIEF_Z…MM` hör ihop med `GROOVE_Z…MM` på samma djup. Kontrollera mot
  `manufacturing/bearbetningar.csv`. Sidan B behåller samma U/V utan spegling.
  Utstick avser modellens fräsområde. Verkstaden verifierar verklig verktygsbana och fixtur.
- U/V/T samt front och sidor står på etiketterna. Råmått och minsta inköpsmått i
  kaplistan lämnas tomma i granskningspaket. Bearbetningsmodellens rågeometri
  är före tillägg för kapmån. `inspection/kontrollplan.csv` följer ordern till mottagning.

## Krav i ett fysiskt provunderlag

Resultatschemat är `custombuild.bookcase-physical-results.v4`.

| Fält | Betydelse |
| --- | --- |
| `measured_assembly_mass_g`, `assembly_mass_uncertainty_g` | Väg hela den tomma möbeln med beslag, skruv och ytbehandling. Ange positiv mätosäkerhet. |
| `carcass_lot.trim_allowance_um`, `back_lot.trim_allowance_um` | Verkstadens kapmån per kant. Obligatorisk och större än noll. |
| `wood_movement.leaf_fitted_permille` | Fuktkvot när luckorna passades in. Saknas den räknas rörelsen från platsens torraste läge. |
| `door_service.required_opening_mdeg` | Vinkelkrav, högst katalogvinkeln. Ett lägre krav behöver `opening_requirement_source`. |
| `door_service.tested_openings[].angle_uncertainty_mdeg` | Vinkelns mätosäkerhet. Måste vara större än noll. |

För skjuvning används det högsta kravet från uppmätt massa inklusive osäkerhet
och beräknad egenvikt, i båda fallen med samtliga hyllraders nyttolast.
Beräkningen inkluderar 160 g per gångjärn och 94 g per platta enligt
[Sugatsune 201B](https://www.sugatsune.com/content/site-assets/201B_PDF/286_287.pdf).
Förankring, skåpsbottnar och mellanbotten kräver fortsatt egna verifierade lastfall.

Provets identitet beror på konstruktionen, regelversionerna och `PHYSICAL_CONTRACT` i
`bookcase_qualification.py`. Ny text eller nya filer i paketet gör inte provet ogiltigt.
Höj `PHYSICAL_CONTRACT` när delarnas geometri, referensytor eller bearbetning får ny innebörd.

## Delarnas identitet

Del-ID är detsamma för samma del i olika revisioner, även när måtten ändras. Kaplistan och
`labels/part-labels.pdf` anger därför revision, designhash och fiberriktning. QR-koden
innehåller designhash och del-ID. Kontrollera båda innan delar från flera utskrifter blandas.

## Kontroll och granskning

- Kundflödet med sex och sju luckor körs mot verklig server i Chromium och WebKit.
- Ägaren är enda kodägare i `CODEOWNERS`. En oberoende granskare behöver utses av ägaren.
- Publiceringsjobben i `cd.yml` är bundna till `pilotens/Custombuild`. I ett annat repo
  faller kontrollen `release-repository-guard` i stället för att jobben tyst hoppas över.
