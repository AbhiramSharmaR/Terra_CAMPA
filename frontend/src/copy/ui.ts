export const APP_NAME = 'GeoCAM'
export const APP_SUBTITLE = 'CAMPA site monitoring · a GeoSpectra application'

export const NOT_AVAILABLE = 'Not available in source record'
export const NOT_RECORDED = 'Not recorded in source'
export const NO_VALUE = '—'

export const FIXTURE_BANNER =
  'DEVELOPMENT FIXTURE DATA — This workspace is showing test fixtures, not official CAMPA records.'

export const DISCLAIMER =
  'GeoSpectra assesses satellite-observable vegetation establishment, development and disturbance. It helps prioritise locations for field verification; it does not certify planting completion or determine legal status.'

export type NavItem = {
  to: string
  label: string
  phase?: number
  description?: string
}

export const NAV_ITEMS: NavItem[] = [
  { to: '/', label: 'Overview' },
  { to: '/sites', label: 'CAMPA Sites' },
  {
    to: '/monitoring',
    label: 'Site Monitoring',
    description: 'Latest verified run per site: assessment, field verification and recent activity.',
  },
  {
    to: '/run-analysis',
    label: 'Run Analysis',
    description: 'Create an immutable run and follow the audited analysis stages.',
  },
  {
    to: '/reports',
    label: 'Reports',
    description: 'Pipeline reports, the GeoCAM Monitoring Assessment and the consolidated summary.',
  },
  {
    to: '/provenance',
    label: 'Data & Provenance',
    description: 'Run manifests, the hash chain, bundle verification and source provenance.',
  },
]

export function unbuiltHeading(phase: number): string {
  return `Arrives in Phase ${phase}`
}

export const OVERVIEW = {
  title: 'Overview',
  lede: 'Registered CAMPA sites, boundary readiness and satellite evidence in one read-only workspace.',
  mapTitle: 'Registered boundaries',
  mapNote: 'Boundaries are drawn from each site record. Select a boundary to focus its summary.',
  summariesTitle: 'Site summaries',
  readinessTitle: 'Readiness checklist',
  recentRunsTitle: 'Recent runs',
  recentRunsNote:
    'Each run is an isolated, run-scoped audit with its own workspace, log and artifact index.',
  emptyTitle: 'No CAMPA sites are registered',
  emptyBody:
    'The API is reachable but the site registry is empty. Add a site record to data/campa_sites to populate this workspace.',
  emptySteps: [
    'Create data/campa_sites/<SITE_ID>/site.json using the evidence-register fields.',
    'Add the original boundary under boundary/ and record its SHA-256 checksum.',
    'Add cache_manifest.json and config.yaml for the prepared satellite cache and plot configuration.',
    'Run python -m geocam_api.sites validate to check the record.',
  ],
}

export const SITES = {
  title: 'CAMPA Sites',
  lede: 'The registered site catalogue. Every value is read from the source record; missing fields are labelled explicitly.',
  catalogueTitle: 'Catalogue',
  openProfile: 'Open site profile',
  startAnalysis: 'Start analysis',
  empty: 'No registered sites yet.',
}

export const EXAMPLE = {
  chip: 'Example plot',
  aboutTitle: 'About this data',
  aboutBody:
    'This is a demonstration plot bundled with GeoCAM. It is not an official CAMPA record; only boundary, cache and coverage readiness are shown.',
  campaLine: 'CAMPA record',
  campaCollapsed: 'No CAMPA administrative record — this is a demonstration plot.',
  imageryWindow: 'Imagery window',
  scenesS2: 'Sentinel-2 scenes',
  scenesS1: 'Sentinel-1 scenes',
  rainfall: 'Rainfall months',
  grid: 'Cached grid',
}

export const MONITORING = {
  title: 'Site Monitoring',
  lede: 'One card per site with its latest completed, bundle-verified run, the assessment verdict and a rainfall-free activity sparkline.',
  empty: 'No verified runs yet. Start an analysis to populate monitoring.',
  noRun: 'No verified run yet',
  startAnalysis: 'Start analysis',
  openWorkspace: 'Open workspace',
  latestRun: 'Latest verified run',
  assessment: 'Assessment',
  fieldVerification: 'Field verification',
  recentActivity: 'Recent activity',
  trend: 'Verdict history',
  noTrend: 'No history yet',
}

export const SITE_PROFILE = {
  profileTitle: 'Official site profile',
  profileNote: 'Evidence-register fields from the source record (blueprint section 3.4).',
  mapTitle: 'Site boundary',
  readinessTitle: 'Readiness and reasons',
  timelineTitle: 'Acquisition-date timeline',
  timelineNote:
    'The timeline shows the prepared cache period and only the markers that are recorded in the source.',
  documentsTitle: 'Supporting documents',
  limitationsTitle: 'Limitations',
  sourceLine: 'Source',
  retrievedLine: 'Retrieved',
  boundarySource: 'Boundary source',
  crsNote: 'Stored coordinates are WGS 84 (EPSG:4326). The projected area is computed in the local UTM zone.',
  noBoundary: 'No boundary geometry is available for this record.',
  backToSites: 'All CAMPA sites',
  registrationLabel: 'Work registration',
  plantationLabel: 'Plantation',
  completionLabel: 'Completion',
  cacheLabel: 'Prepared satellite cache',
}

export const RUNS = {
  columns: ['Run', 'Site', 'Requested', 'Status', 'Output'],
  empty: 'No runs have been created.',
}

export const DEV = {
  title: 'Effect laboratory',
  lede: 'Development-only inspection of the React Bits effects, theme behaviour and reduced-motion handling.',
  statesTitle: 'Application states',
  statesLede: 'Preview the boot, empty, error and not-found states without leaving the app.',
}

export const BOOT = {
  title: 'GeoCAM',
  line: 'Reading the CAMPA site registry',
}

export const NOT_FOUND = {
  title: 'This page does not exist',
  body: 'The requested route is not part of the GeoCAM workspace.',
  action: 'Return to overview',
}

export const ERROR = {
  title: 'The workspace could not load',
  body: 'The GeoCAM API did not respond as expected. Confirm that the read-only API is running and try again.',
  action: 'Try again',
}

export const SETTINGS = {
  theme: 'Theme',
  field: 'Field',
  canopy: 'Canopy',
  system: 'Match system',
  reduceEffects: 'Reduce effects',
  showEffectsAnyway: 'Show effects anyway',
  reduceEffectsHint: 'Disables animated backgrounds and honours your system reduced-motion setting.',
}

export const HEALTH = {
  ok: 'API connected',
  down: 'API unavailable',
}

export const RUN_STATUS: Record<string, string> = {
  queued: 'Queued',
  pending: 'Waiting',
  running: 'Running',
  completed: 'Completed',
  failed: 'Did not complete',
  cancelled: 'Cancelled',
  interrupted: 'Interrupted',
}

export const STEP_STATUS: Record<string, string> = {
  pending: 'Pending',
  running: 'Running',
  completed: 'Completed',
  failed: 'Stopped',
  cancelled: 'Cancelled',
}

export const RUN_ANALYSIS = {
  title: 'Run analysis',
  lede: 'Start an immutable, run-scoped audit of this site against its prepared satellite cache. Each run gets its own workspace, log and artifact index.',
  cacheTitle: 'Prepared cache',
  stagesTitle: 'Observable stages',
  stagesNote:
    'These stages come from the site pipeline configuration and mirror the blueprint sequence. Progress is reported only from real pipeline output.',
  startAction: 'Start analysis',
  starting: 'Creating run…',
  blockedTitle: 'This site cannot run yet',
  blockedNote:
    'The run was refused before anything executed. Fix the reasons below and try again.',
  noPipeline:
    'This site has no pipeline block in config.yaml, so it cannot run the pipeline.',
  sourceLine: 'Pipeline source',
  plotLine: 'Plot identifier',
  expectedCacheLine: 'Expected cache key',
  recentRunsTitle: 'Runs for this site',
  recentRunsEmpty: 'No runs have been created for this site.',
  isolationNote:
    'The source cache under data/audit is read-only. A run copies it into runs/<run_id>/workspace and never writes back.',
}

export const LIVE_RUN = {
  title: 'Live run',
  stageTitle: 'Stage progress',
  consoleTitle: 'Pipeline output',
  consoleNote: 'Streamed verbatim from the pipeline subprocess. No lines are generated by the interface.',
  cancelAction: 'Cancel run',
  cancelling: 'Cancelling…',
  stdoutTab: 'stdout',
  stderrTab: 'stderr',
  waiting: 'Waiting for output…',
  finishedNote: 'The run has finished; the console is paused.',
  openDetail: 'Open workspace',
  openWorkspaceHint: 'The workspace opens when the run completes.',
  backToSite: 'Back to site',
}

export const RUN_DETAIL = {
  title: 'Run detail',
  summaryTitle: 'Run summary',
  verdictTitle: 'Verdict',
  artifactsTitle: 'Artifacts',
  artifactsEmpty: 'No artifacts have been indexed yet.',
  artifactsNote:
    'Artifacts are indexed from the run workspace with a SHA-256 digest for each file.',
  download: 'Open',
  stagesTitle: 'Stage timeline',
  provenanceTitle: 'Run provenance',
  cacheCheckTitle: 'Source cache check',
  cacheCheckOk: 'The protected source cache was unchanged before and after the run.',
  cacheCheckUnknown: 'The source cache check has not been recorded yet.',
  cacheCheckChanged: 'The source cache changed during this run; its outputs are not trusted.',
  isFixtureNote: 'This run was created from a development fixture record.',
  backToLive: 'Back to live run',
  backToSite: 'Back to site',
}

