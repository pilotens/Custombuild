# Bokhyllan · aktuell status

Gäller fast, stående bokhylla med infälld rygg, GN 970-vinklar och valfria
J95-luckor i en 700 mm hög underskåpsrad. Paketversion: `shelving-workshop-review.v26`.
Äldre steg finns i [historiken](BOOKCASE_DELIVERY_HISTORY.md).

| Nivå | Läge |
| --- | --- |
| Granskningspaket | Kan skapas och hämtas av kunden. |
| Betalt prov av ett fack | Väntar på besluten nedan. |
| Verkstadsritningar och order | Spärrade. Registret över fysiska prov är tomt. |

`physical_cutting_authorized` är alltid `false`.

## Beslut som behövs före ett betalt prov

1. **Luckornas konstruktion.** En lucka i massiv valnöt rör sig i hela sin bredd.
   Med 2 mm fri springa räcker den till följande ökning av fuktkvoten efter inpassning:

   | Luckbredd | Rörelse per procentenhet | Högsta ökning |
   | ---: | ---: | ---: |
   | 586 mm (sju fack) | 1,61 mm | 1,1 procentenheter |
   | 688 mm (sex fack) | 1,89 mm | 1,0 procentenheter |
   | 800 mm (gångjärnets gräns) | 2,19 mm | 0,8 procentenheter |

   Beräkningen använder den tangentiella koefficienten 0,00274 och drar av
   breddtoleransen 0,10 mm. Välj formstabil lucka, smalare luckor eller ändrad springa.
   Ett nytt luckmaterial kräver också prov av gångjärnets skruvfäste.
2. **Vinkelkrav.** 93° är gångjärnets katalogvinkel, utan angiven tolerans. Ange den
   vinkel som användningen kräver i provspecifikationen, med källa. Utan ett sådant krav
   gäller 93° efter avdrag för mätosäkerhet.
3. **Kapmån och råämnen.** Verkstaden anger kapmån per kant. Toppens och mellanbottnens
   färdiga längd är 4254 mm för sex fack i hela millimeter. Ämnet måste vara längre än så.

## Krav i ett fysiskt provunderlag

Resultatschemat är `custombuild.bookcase-physical-results.v3`.

| Fält | Betydelse |
| --- | --- |
| `carcass_lot.trim_allowance_um`, `back_lot.trim_allowance_um` | Verkstadens kapmån per kant. Obligatorisk och större än noll. |
| `wood_movement.leaf_fitted_permille` | Fuktkvot när luckorna passades in. Saknas den räknas rörelsen från platsens torraste läge. |
| `door_service.required_opening_mdeg` | Vinkelkrav, högst katalogvinkeln. Ett lägre krav behöver `opening_requirement_source`. |
| `door_service.tested_openings[].angle_uncertainty_mdeg` | Vinkelns mätosäkerhet. Måste vara större än noll. |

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
