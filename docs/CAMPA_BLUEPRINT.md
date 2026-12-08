GEOSPECTRA
CAMPA Monitoring
Frontend & Demonstration Blueprint
Refined product scope • real-site data plan • live audit workflow • QGIS layers • flagship PDF

PRODUCT DIRECTION
GeoSpectra is a satellite-based monitoring and evidence-support platform for CAMPA compensatory afforestation sites. It assesses satellite-observable vegetation establishment, development and disturbance over time, and helps prioritise locations for field verification. It does not certify planting completion or determine legal compliance.

Agent-ready implementation specification | December 2026

 1. Executive decision
The final demonstration is narrowed to one use case: monitoring three genuine CAMPA compensatory-afforestation sites. Do not build the final presentation around mining, urban expansion or unrelated land-change scenarios. Those may remain future extensions, but they are out of scope for this delivery.
The product question is: Given an officially documented CAMPA plantation site, what does satellite evidence show about vegetation condition and development after the reported activity, where are potential areas of concern, and what additional field or administrative verification is needed?
Product promise
•	Show the official site identity, reported activity, boundary, area and administrative progress information where accessible.
•	Analyse historical and recent satellite observations within the site boundary.
•	Track vegetation indicators over time, with seasonality, cloud/valid-pixel coverage and rainfall context.
•	Map spatially concentrated improvement or decline candidates.
•	Compare with a suitable control area when scientifically defensible.
•	Generate a reproducible, site-specific CAMPA monitoring assessment with source data and limitations.
Claims the product must not make
•	Do not claim satellite imagery proves saplings were physically planted, their count, species, survival percentage or official completion.
•	Do not equate NDVI increase with plantation success or causal impact.
•	Do not call a satellite-derived result a legal finding, fraud finding or official CAMPA audit.
•	Keep administrative status (from records) separate from satellite evidence (from imagery).
•	Do not invent confidence values, change polygons, class predictions, site records or missing observations.
2. Current pipeline capability assessment
Based on the last repository inspection described in the project conversation—not a fresh checkout or verification of the current branch—the audit engine has substantial temporal-analysis functionality, but it is not yet a complete CAMPA monitoring product or judge-ready interactive application.
Capability	Last known state	Implication
Sentinel-1 / Sentinel-2 time-series acquisition and preparation	Implemented in the audit pipeline; dataset-specific coverage must be checked	Can support satellite-observable vegetation monitoring when suitable data are available.
Vegetation indices and annual/seasonal summaries	Implemented	Useful foundation for development trajectories.
Control matching and Difference-in-Differences	Implemented in the audit phases inspected	Potentially useful, but depends on intervention date, adequate pre/post periods and defensible controls.
Persistence / changepoint analysis	Implemented with minimum-data gates	May be unavailable for short time series; UI must explain why.
Spatial change polygons and cover summaries	Phase 4 functionality reported as implemented	Must validate actual site outputs, thresholds, spatial accuracy and semantics.
Verdict / confidence	Implemented with evidence gates; null confidence can occur	Do not force every site into success/failure.
CAMPA site catalogue and official record ingestion	Not established by the last inspection	Needs a new data-ingestion and site registry layer.
CAMPA-specific stage classification	Not established	Cannot infer official stages solely from NDVI. Requires official progress records and an explicitly defined evidence rubric.
Semantic plantation/land-cover model prediction	Not established; prior inspection found TerraMind embeddings but no downstream segmentation head or prediction raster	Do not show WorldCover remapping as GeoSpectra model output.
HTTP API and frontend	No implemented backend/frontend was found in the last inspection	Need API/job orchestration and a new CAMPA-focused frontend.
Rich multi-page CAMPA PDF	Existing report generator was reported as limited/single-page	Needs a dedicated multi-page report generator.
Repeated/identical PNG issue	Reported by user; root cause not yet established	Must complete read-only forensic investigation, fix and regression-test before relying on charts.

Bottom line: the existing pipeline can likely provide part of the required satellite time-series analysis. It cannot yet, on the evidence available, deliver the full requested workflow end-to-end: select a real CAMPA site, retrieve its official records, run an isolated audit through a frontend, assign a defensible plantation stage and generate a polished CAMPA report. That is the remaining implementation scope.
3. CAMPA data acquisition: three real sites
Use e-Green Watch as the first official discovery source. The portal exposes categories for registered compensatory-afforestation sites, plantation work sites, progress reports, work estimates, site photographs, GIS-based monitoring and polygon viewing/downloading. Availability and completeness vary by record; do not assume every site has every field or downloadable asset.
Official starting point: https://egreenwatch.nic.in/
The National CAMPA guidelines describe year-wise KML folders for plantation activities and associated attribute sheets. They also describe plantation journals, physical/financial progress, photographs, inspection reports and monitoring/evaluation records. These are the preferred administrative evidence types to seek for each selected site.
3.1 Site selection rule
Select three actual sites only after confirming the site record, polygon and supporting evidence. Prefer Karnataka for a coherent regional demonstration, but do not force the state choice if records are incomplete. A site with a strong polygon and multi-year imagery is more useful than a famous site with no usable records.
Required field / file	Purpose	Acceptance rule
Official site/work ID and portal record	Proves the site is a real registered work	Capture source URL/page and retrieval date.
Compensatory-afforestation classification	Distinguishes CA from non-CA plantation work	Do not accidentally select a general plantation site.
KML/KMZ polygon	Defines monitoring AOI	Valid polygon, correct location, inspect geometry and area.
Forest division / range / district	Administrative identity	Record as published; do not infer missing details.
FCA project / CA land linkage	Connects plantation to compensatory-afforestation obligation	Capture where exposed; mark unavailable otherwise.
Work / plantation year and activity	Sets event timeline	Use official record; distinguish work registration, planting and completion dates.
Reported area and activity details	Comparison with mapped area and scope	Preserve units and source wording.
Progress report / plantation journal / completion record	Administrative progress evidence	Capture stage/status and reporting date if available.
Photographs / inspection or FSI evaluation report	Independent supporting evidence	Keep source, date and provenance.
Satellite observations	Remote-sensing evidence	Prefer sufficient seasonal observations before and after reported activity.

3.2 Site readiness scoring
•	A — Demonstration-ready: official site record + polygon + reported activity year/date + at least two complete post-activity seasonal cycles + useful pre-activity observations + supporting administrative record.
•	B — Limited: official record and polygon exist, but date, progress documents or satellite coverage are incomplete. Show as limited-evidence, not as a complete success/failure assessment.
•	C — Reject for flagship demo: no verifiable CAMPA identity, no usable boundary, ambiguous plantation date or inadequate imagery.
For the current audit engine, aim for at least two complete post-plantation seasons to clear the previously observed minimum post-season gate. Three or more years are preferable for persistence claims. The exact number of pre-periods and valid observations must be checked against the actual configuration and verdict rules.
3.3 Data extraction procedure
1.	Open e-Green Watch and navigate to Registered Sites for Conditional (Compensatory Afforestation) plantations and/or the relevant plantation-work and GIS polygon views.
2.	Filter or browse Karnataka and inspect the available division/range/site records. Do not select a site solely from a state-level summary statistic.
3.	Open candidate site records and capture the official identifiers, activity type, area, dates and linked FCA/CA information.
4.	Download the site KML/KMZ where available. Save the original file unchanged and record its source URL and retrieval date.
5.	Download or capture linked progress reports, plantation journal details, photographs, inspection reports and completion information where public access permits.
6.	Load each boundary in QGIS. Check CRS, geometry validity, polygon area, location and whether the polygon is plausible for the stated site.
7.	Create a site evidence register with one row per site and explicit missing-data fields.
8.	Only after the three sites pass readiness checks, acquire Sentinel data and prepare reusable local caches.
3.4 Evidence register schema
Field	Example / format
site_id	Official e-Green Watch identifier; never invent
site_name	Portal wording
state / district / division / range	As recorded by source
work_type	Compensatory Afforestation / exact official category
fca_project_id	If available
activity_type	CA / ANR / AR / other exact recorded activity
reported_work_year	Financial or calendar year, clearly labelled
plantation_date	Exact date or null; do not substitute registration date
reported_area_ha	Numeric + original source value
boundary_file	Original KML/KMZ path and checksum
progress_status	Exact official status + date
supporting_documents	URLs / filenames / dates
satellite_period	Available pre/post date range
readiness_grade	A / B / C with explanation
limitations	Missing dates, documents, clouds, geometry issues

4. What GeoSpectra should assess
4.1 Separate administrative stage from satellite evidence
Do not produce one opaque label called 'plantation stage' from imagery. Show two independent tracks:
Track	Possible values	Evidence source
Administrative progress	Not reported / approved or planned / work registered / implementation reported / completion reported / unclear	Official CAMPA/e-Green Watch records and documents. Use exact source terminology.
Satellite vegetation evidence	Insufficient observations / no clear increase detected / increasing vegetation indicators / sustained vegetation indicators / potential decline or disturbance	Sentinel time series, valid-pixel coverage, seasonal comparisons and spatial analysis.

A third derived assessment may summarise whether the satellite evidence is consistent with the reported progress, but must be phrased as 'consistent', 'needs review' or 'cannot assess', not as proof that work happened.
4.2 Core analysis outputs
•	Site boundary, boundary area and geometry-quality checks.
•	Pre- and post-activity satellite composites with acquisition dates.
•	NDVI (and optionally EVI/NDMI if already implemented and validated) time series, seasonal summaries and valid observation counts.
•	Rainfall context where a reliable series is available.
•	Plot/control comparison only when a defensible control is available and matching diagnostics are acceptable.
•	Spatial vegetation-change raster and candidate polygons only when produced by validated code and thresholds.
•	Evidence sufficiency, unavailable analyses and reasons.
•	Run-scoped provenance manifest and hashes.
4.3 Suggested assessment language
Assessment state	UI wording
Positive evidence	Vegetation indicators increased or remained elevated across the available post-activity observations.
Review required	One or more areas show persistent decline or unexpected change relative to the selected baseline.
Insufficient evidence	Available observations, dates or data quality do not support a reliable assessment.
No clear change detected	The configured method did not identify qualifying change; this is not proof that no change occurred.

5. Real-time judge demonstration architecture
The judge should be able to select one of three pre-registered CAMPA sites, press Run Monitoring Analysis, watch the analysis stages, inspect maps/charts, and generate the site's PDF during the demonstration. This is achievable only if the expensive satellite acquisition/preprocessing is prepared in advance and cached. Do not depend on live internet downloads during the presentation.
5.1 Two-stage data strategy
Prepared before demo	Executed live when judge selects a site
Official site metadata and original KML/KMZ	Load the selected site's metadata and boundary.
Validated/reprojected boundary and AOI grid	Create a new run ID and immutable run directory.
Satellite scenes downloaded for agreed date range	Resolve the already-prepared scene/cache manifest for that site.
Cloud masks, calibrated imagery and reusable preprocessing cache	Run configured time-series aggregation and audit stages against the prepared cache.
Reference/control candidates and documented configuration	Run matching, temporal statistics, change analysis and verdict gates.
Software/model versions and source manifests	Generate charts from the selected run's own output files.
Report template and map styling	Assemble the site-specific PDF from that run and verify its provenance.

5.2 Live user journey
9.	Open CAMPA Site Portfolio; three verified site cards and map pins are visible.
10.	Select Site A. Show official metadata, boundary, reported activity date and data-availability timeline.
11.	Click Run Monitoring Analysis. Backend creates a unique run ID and queues a job.
12.	Show truthful stages: validate site and boundary → verify cached source coverage → build seasonal series → calculate vegetation indicators → compare control (if enabled) → spatial change analysis → evaluate evidence gates → generate charts → build report → verify bundle.
13.	Poll job status and display stage-specific progress. Do not invent percentage progress if the backend cannot measure it.
14.	On completion, update the workspace using artifacts from that exact run ID.
15.	Open the trajectory, map layers, evidence table and provenance panel.
16.	Click Generate / Open CAMPA Monitoring Report. Build the PDF from the same run ID and show its completion and checksum.
17.	Repeat for Site B or C if time permits. Make clear that each site has an independent analysis and bundle.
5.3 Why not download imagery live?
Satellite search, download, cloud filtering and preprocessing can be slow or network-dependent. A live download can fail or consume the entire judging slot. The credible demonstration is a live analysis run over pre-acquired, traceable source data. The UI must disclose that the imagery cache was prepared earlier. If live acquisition is later added, make it an optional separate step with clear status and fallback.
5.4 Required backend capabilities
Endpoint / service	Purpose
GET /api/v1/campa/sites	List only verified registered demo sites and metadata.
GET /api/v1/campa/sites/{site_id}	Return official fields, boundary reference, data coverage and readiness.
POST /api/v1/campa/sites/{site_id}/runs	Create run ID and start the pipeline using that site's configuration/cache.
GET /api/v1/jobs/{run_id}	Return state, stage, timestamps, errors and outputs.
GET /api/v1/runs/{run_id}	Return summary, verdict/evidence, data coverage and artifact index.
GET /api/v1/runs/{run_id}/timeseries	Return exact chart series sourced from run CSVs.
GET /api/v1/runs/{run_id}/layers	Return raster/vector layer metadata and URLs.
POST /api/v1/runs/{run_id}/report	Generate site-specific PDF from the selected run.
GET /api/v1/runs/{run_id}/provenance	Return manifest, hashes and bundle verification.

The API must call existing Python entry points or stable service functions. Do not duplicate scientific analysis in JavaScript. Use a background job worker for long-running runs. Enforce path safety and run-scoped artifact lookup.
5.5 Demo reliability controls
•	Each site has its own site ID, plot ID, configuration, cache manifest, run ID, output directory and bundle ID.
•	Charts must read from the selected run's own analysis artifacts; never from a global 'latest' directory.
•	Before each demo, verify source-cache completeness, disk space, expected runtime and report generation.
•	Provide a pre-generated fallback report and a clearly labelled replay mode in case a live run fails. Never pretend a replay is a fresh run.
•	Run a rehearsal with network disabled to prove the live workflow does not require downloads.
•	Keep the three sites' original input files immutable and record checksums.
6. Refined frontend information architecture
Build one focused CAMPA workspace. Remove the earlier generic classification showcase, national mining/urban demos and broad multi-use-case catalogue from the primary navigation.
Navigation	Purpose and key content
Overview	Three-site portfolio, map, site readiness, latest run status and recent reports.
CAMPA Sites	Verified site catalogue with administrative details, boundary, reported activity and data readiness.
Site Monitoring	Selected site's map-first analysis workspace with imagery, NDVI timeline, spatial evidence and assessment.
Run Analysis	Date range/configuration review, cache readiness, start button, stage log and run status.
Reports	Site reports, consolidated three-site summary, generation time, run ID and verification status.
Data & Provenance	Source documents, satellite scene inventory, raster metadata, checksums, bundle verification and limitations.

6.1 Overview screen
•	Map with exactly the three verified CAMPA site boundaries; do not show unverified demo pins.
•	Three compact site summaries: official work status, satellite evidence status, date range and last run.
•	Data readiness indicator: boundary verified, official metadata available, satellite cache ready, sufficient temporal coverage.
•	Recent runs table with site ID, run ID, date range, status, evidence state and report link.
6.2 Site profile and analysis workspace
•	Header: site name, official identifier, state/district/division/range, reported activity and area.
•	Large map canvas with boundary and selectable raster/vector layers.
•	Layer list: true colour, false colour, NDVI, change raster, candidate polygons, cloud/valid-observation mask. Only show layers that exist.
•	Date/year selector restricted to actual acquisition/composite dates.
•	Before/after swipe or side-by-side comparison with exact dates and matching stretch.
•	Right-side inspector for clicked pixel/polygon: values, date, area, valid observations and source references where available.
6.3 Trajectory panel
•	NDVI plot and matched-control NDVI as separate series; show uncertainty only if persisted by the analysis.
•	Rainfall as a separate aligned chart, with units and aggregation period.
•	Plantation/work date as a marker only when supported by an official record.
•	Show missing seasons, valid-pixel counts and cloud coverage.
•	Show matching diagnostics and DiD estimate only if those outputs exist and gates pass.
6.4 Spatial evidence panel
•	Map improvement/decline candidates only if the algorithm produced them.
•	For each polygon show area, first/last observation, persistence, method and supporting dates where available.
•	Show no-change and no-data states distinctly.
•	Provide QGIS-compatible GeoTIFF/GeoJSON/GeoPackage downloads only for verified artifacts.
6.5 Assessment and evidence panel
•	Separate official administrative progress from satellite-derived evidence.
•	Show evidence state, confidence label if supported, gates passed/failed and reasons.
•	Make every statement traceable to a record, time-series row, raster or analysis artifact.
•	Field verification recommendations should identify locations and reasons, not allege wrongdoing.
6.6 Visual design
•	A restrained forest-science palette: deep forest green, warm off-white, sage, charcoal and a restrained amber for review states.
•	Use map-first layouts; avoid a generic wall of equal-sized KPI cards.
•	Large maps and charts, small clear metadata, generous whitespace, consistent legends and units.
•	Every map has title, date, CRS/resolution where relevant, legend, scale bar and source.
•	Every chart has axes, units, date range, observation counts and source note.
•	Design loading, empty, insufficient-data, error and stale-data states as carefully as success states.
•	Use real site imagery only when its source and date are known; do not use decorative stock forest images as evidence.
7. QGIS and GeoTIFF demonstration standard
A GeoTIFF is a georeferenced raster. It is not automatically a map image or a classified result. Each raster must have a documented meaning, units, band description, CRS, pixel size, NoData value, acquisition/composite date and processing provenance.
Layer	What to explain in QGIS	Display rule
True-colour composite	Approximate natural-colour satellite view	State sensor, date, band combination and resolution.
False-colour composite	NIR-based view that makes vegetation patterns easier to see	Explain band assignment; healthy vegetation often appears red in common NIR composites.
NDVI raster	Per-pixel vegetation index derived from red and NIR reflectance	Use a labelled numeric ramp; NDVI is an indicator, not a sapling count.
NDVI difference/change raster	Difference between two defined dates/seasons	Legend must state subtraction order, units/range and threshold.
Candidate change polygons	Vectorised regions meeting configured change criteria	Call candidates/areas for review, not confirmed plantation failure.
Cloud/valid-observation mask	Which pixels were usable in the time series	Show missing/invalid pixels so absence of evidence is not mistaken for loss.
Reference land-cover raster	External product such as ESA WorldCover, if used	Label as external reference, never GeoSpectra model prediction.

QGIS demo sequence: load the official KML boundary; inspect CRS and geometry; add pre-activity true-colour composite; add post-activity composite; add NDVI rasters; style the NDVI/change layer with a legend; toggle layers; inspect selected pixels/polygons; show the exported raster metadata and area calculation. Use the same site and dates as the frontend report.
Do not describe a single-band NDVI GeoTIFF as a land-cover classification. Do not claim a classified raster exists unless the actual model pipeline produced and validated it.
8. Flagship CAMPA PDF report
Generate one polished, site-specific report per CAMPA site and one short consolidated report comparing the three sites. The report is a monitoring assessment, not an official CAMPA completion certificate or legal audit.
Section	Contents
Cover	GeoSpectra CAMPA Monitoring Assessment; site identity; official ID; reporting period; run ID; report date; restrained site map.
1. Executive summary	Reported activity; satellite period; data sufficiency; assessment state; 3–5 key findings; important caveat.
2. Official site profile	Portal record, work type, plantation year/date, area, division/range/district, boundary source and administrative progress records.
3. Study area and boundary	Locator map, detailed boundary map, geometry checks, reported versus GIS area and discrepancies.
4. Data inventory	Sentinel-1/2 observation dates, scene counts, cloud/valid-pixel coverage, rainfall source, external reference layers.
5. Methodology	Pre/post windows, seasonal aggregation, masking, indices, control selection, matching diagnostics, thresholds and limitations.
6. Before/after imagery	Matched true-colour images with dates, scale, boundary and captions.
7. Vegetation trajectory	NDVI time series, rainfall context, intervention marker, valid sample counts and control comparison if valid.
8. Spatial evidence	NDVI/change maps, candidate polygons, area statistics, no-data regions and inspection locations.
9. Monitoring assessment	Administrative progress summary beside satellite evidence; evidence state; gates; reasons; field-review priorities.
10. Limitations and recommendations	What can/cannot be concluded; missing records; cloud/resolution limitations; suggested field checks.
Appendix: reproducibility	Input file list, source identifiers, CRS/resolution, configuration, software version, run/bundle IDs, hashes and bundle verification.

8.1 Report visual direction
•	Editorial scientific report, not a generic office template: deep green section titles, warm white background, muted sage panels and amber review highlights.
•	Use one dominant map or chart per page rather than many tiny figures.
•	Every map includes legend, scale, north arrow where appropriate, date, source and CRS/resolution note.
•	Every graph includes units, time range, observation counts and a short interpretation.
•	Use a consistent site colour across the frontend and PDF.
•	Keep technical logs and full metadata in the appendix; keep the main narrative readable.
•	Generate every number, chart and map from the selected run's artifacts. Include the run ID in the report footer.
8.2 Consolidated three-site report
•	A comparison table with site ID, official activity year, reported area, satellite period, evidence sufficiency and assessment state.
•	Three small locator maps and one comparable NDVI panel only where metrics and methods are comparable.
•	Explain differences in site data quality; do not rank sites if periods, methods or evidence quality differ.
•	Summarise cross-site limitations and recommended follow-up.
9. Fixes and validation gates before frontend integration
18.	Complete the read-only investigation of identical PNGs. Compare hashes, bundle IDs, analysis IDs, input CSV/JSON hashes and chart call paths.
19.	Fix confirmed run/bundle isolation defects. Every chart/report/map must use one explicit run ID and its own artifacts; remove ambiguous global latest lookups from report paths.
20.	Add regression tests that create two deliberately different small input datasets and assert different underlying series and correctly scoped chart inputs.
21.	Verify each candidate CAMPA site has a unique polygon, cache manifest, date coverage, configuration and analysis outputs.
22.	Run existing tests in the geospectra-app environment; record exact command and result.
23.	Run inspect_cache, inspect_analysis and verify_bundle for each site/run.
24.	Check raster CRS, transform, bounds, dimensions, band descriptions, NoData and area calculations in QGIS.
25.	Check PDF figures against source CSVs and ensure all values are run-scoped.
26.	Perform a no-network presentation rehearsal and test report generation from a clean run.
10. Implementation roadmap for the coding agent
Phase	Work package	Exit criteria
0. Truth audit	Reinspect current branch, git status, tests, pipeline/report schemas, duplicate PNG root cause and model output status.	Written verified current-state report; no speculative refactor.
1. CAMPA data registry	Define site manifest schema; ingest official site metadata, original KML/KMZ and progress documents; create three candidate records.	Three genuine candidate sites with source references and readiness grades.
2. Data preparation	Validate boundaries; acquire Sentinel data; create immutable per-site caches and source manifests.	All three caches verified; coverage and missing periods documented.
3. Pipeline CAMPA validation	Run existing audit separately per site; identify unsupported outputs and required minimal extensions.	Three independent analyses; limitations and test results documented.
4. Run/API orchestration	Implement site catalogue, run creation, job status, run-scoped artifacts, report generation and provenance endpoints.	Select site → run pipeline → poll status → inspect outputs works end-to-end.
5. CAMPA frontend	Implement portfolio, site profile, analysis workspace, trajectory, spatial evidence, assessment and reports.	Every displayed value comes from API/artifact; no mock production data.
6. PDF and QGIS parity	Generate site report and consolidated report; validate GeoTIFF/GeoJSON in QGIS.	PDF maps/charts match selected run; QGIS layers open correctly.
7. Demo hardening	Warm caches, offline rehearsal, fallback replay, error handling and judge walkthrough.	A reliable live analysis/report demo for each of three sites.

11. Ready-to-use agent kickoff prompt
You are working in the GeoSpectra repository. Use the attached CAMPA Monitoring Frontend & Demonstration Blueprint as the product specification.

First perform a READ-ONLY repository and data audit. Do not start frontend implementation yet.

1. Inspect the current branch, git status, existing audit pipeline, report generator, tests, cache/bundle layout and all available plot datasets.
2. Investigate the identical-PNG issue using SHA256 hashes and trace each chart to its exact run-scoped CSV/JSON inputs. Do not modify or regenerate files during this investigation.
3. Assess the existing pipeline against the CAMPA requirements in the blueprint. Clearly separate implemented, partially implemented and missing capabilities.
4. Inspect the existing CAMPA/e-Green Watch candidate data only if present locally. Do not scrape behind authentication, bypass access controls, or invent site records.
5. Produce a concise implementation plan with exact files/modules, required schemas, tests, risks and dependencies.

Important constraints:
- Preserve the working audit pipeline; no repository-wide refactor.
- No fabricated CAMPA sites, administrative stages, raster layers, metrics, confidence or reports.
- Do not present ESA WorldCover as GeoSpectra model output.
- Do not claim satellite imagery proves planting, sapling survival or official completion.
- Do not download large datasets or launch expensive processing without approval.
- Keep each site, cache, run, chart, report and provenance bundle isolated by explicit IDs.
- A frontend live demo must run analysis over pre-acquired, verified local caches; it must not depend on live satellite downloads.
- Report exact commands and test results. Stop after the investigation and plan; wait for approval before implementation.
12. Definition of done
•	Three genuine CAMPA compensatory-afforestation sites are documented with official source references and validated boundaries.
•	Each site has its own source cache, configuration, run ID, output artifacts, charts and verified provenance bundle.
•	The repeated-PNG issue is resolved and covered by regression tests.
•	The frontend lets a judge select a site and initiate an analysis using pre-acquired data, observe real job stages and inspect the resulting outputs.
•	The site assessment clearly separates official progress records from satellite-derived evidence.
•	QGIS opens the exported GeoTIFFs and vectors with correct CRS, extent, band meaning and legends.
•	The site-specific CAMPA PDF is generated during the demonstration from the selected run and matches the frontend.
•	A consolidated three-site report compares evidence without misleading rankings.
•	The entire demonstration can be rehearsed without network access and includes a transparently labelled fallback replay.
13. Sources and scope notes
Project-source alignment: the uploaded GeoSpectra Unified Project Context (15 November 2026) defines a two-phase architecture: Baseline land-cover classification API and Extension for temporal suspicious land-use change monitoring. This refined CAMPA product specification is a focused demonstration direction for the monitoring extension; it does not silently redefine the separate hackathon Baseline.
The uploaded Problem Identification and Proposed Methodology documents describe a broader illegal-land-use monitoring project and state that study area, labels, boundaries and implementation choices were open assumptions. They do not establish that CAMPA-specific functionality or three CAMPA datasets already exist.
Official external starting points:
•	e-Green Watch portal: https://egreenwatch.nic.in/
•	National CAMPA guidelines (monitoring, verification, reporting and KML instructions): https://nationalcampa.nic.in/dashboard/GuidelinesPDF/67a1a64124e31.pdf
•	National CAMPA monitoring and evaluation chapter: https://nationalcampa.nic.in/dashboard/notice_boardsPDF/66fa8c407bc6d.pdf
•	FSI e-Green Watch operational manual: https://fsi.nic.in/fsi-result/egreenwatch-operational-manual-41220pdf.pdf
This document is an implementation plan, not evidence that the three sites have been selected or that all proposed features are implemented. Verify current repository state and current portal availability before execution.
