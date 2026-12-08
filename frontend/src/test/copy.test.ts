import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const COPY_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'copy')

const BANNED_TERMS = [
  'proves',
  'proof',
  'certified',
  'verified planting',
  'survival rate',
  'fraud',
  'compliant',
  'non-compliant',
  'official audit',
  'success',
  'failure',
]

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) return sourceFiles(path)
    return entry.name.endsWith('.ts') ? [path] : []
  })
}

describe('copy rules', () => {
  it('contains no banned assessment terms', () => {
    const files = sourceFiles(COPY_DIR)
    expect(files.length).toBeGreaterThan(0)
    const violations: string[] = []

    for (const file of files) {
      const text = readFileSync(file, 'utf8').toLowerCase()
      for (const term of BANNED_TERMS) {
        if (text.includes(term)) violations.push(`${file}: ${term}`)
      }
    }

    expect(violations).toEqual([])
  })
})
