/** Human labels for the blueprint 3.4 evidence-register fields. */
export const FIELD_LABELS = {
  site_id: 'Official site ID',
  site_name: 'Site name',
  state: 'State',
  district: 'District',
  division: 'Division',
  range: 'Range',
  work_type: 'Work type',
  fca_project_id: 'FCA project / CA land linkage',
  activity_type: 'Activity type',
  reported_work_year: 'Reported work year',
  registration_date: 'Registration date',
  plantation_date: 'Plantation date',
  completion_date: 'Completion date',
  reported_area_ha: 'Reported area (ha)',
  reported_area_source_value: 'Reported area, source wording',
  boundary_file: 'Boundary file',
  progress_status: 'Progress status',
  supporting_documents: 'Supporting documents',
  satellite_period: 'Satellite period',
  readiness_grade: 'Readiness grade',
  readiness_explanation: 'Readiness explanation',
  limitations: 'Limitations',
  source_url: 'Source URL',
  retrieved_date: 'Retrieval date',
} as const

export type FieldKey = keyof typeof FIELD_LABELS
