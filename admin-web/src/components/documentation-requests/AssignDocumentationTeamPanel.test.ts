import { describe, expect, it } from 'vitest'
import { isManageTeamSectionVisible } from './AssignDocumentationTeamPanel'

describe('Manage Team visibility', () => {
  it('shows Manage Team sections immediately when the request is manageable (no accordion)', () => {
    expect(isManageTeamSectionVisible(true)).toBe(true)
  })

  it('hides Manage Team for completed or archived (read-only) requests', () => {
    expect(isManageTeamSectionVisible(false)).toBe(false)
  })
})
