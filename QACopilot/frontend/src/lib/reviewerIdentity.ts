const STORAGE_KEY = 'qacopilot.reviewerIdentity'

/** Name/email of the person reviewing Golden Test candidates — persisted so it
 *  only needs to be entered once per browser, not re-typed per candidate. */
export function getReviewerIdentity(): string {
  try {
    return localStorage.getItem(STORAGE_KEY)?.trim() || ''
  } catch {
    return ''
  }
}

export function setReviewerIdentity(name: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, name.trim())
  } catch {
    // localStorage unavailable (private browsing etc.) — non-fatal, field stays session-only
  }
}
