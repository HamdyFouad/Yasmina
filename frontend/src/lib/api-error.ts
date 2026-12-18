import axios from 'axios'

interface FastApiValidationIssue {
  loc?: unknown[]
  msg?: string
  type?: string
}

function detailText(detail: unknown): string | null {
  if (typeof detail === 'string') {
    return detail
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((issue) => {
        if (typeof issue !== 'object' || issue === null) {
          return null
        }
        const typed = issue as FastApiValidationIssue
        return typeof typed.msg === 'string' ? typed.msg : null
      })
      .filter((message): message is string => message !== null)
    if (messages.length > 0) {
      return messages.join('; ')
    }
    return null
  }
  if (typeof detail === 'object' && detail !== null) {
    const message = (detail as Record<string, unknown>)['message']
    if (typeof message === 'string') {
      return message
    }
  }
  return null
}

function extractDetailData(data: unknown): unknown {
  if (typeof data !== 'object' || data === null) {
    return null
  }
  return (data as Record<string, unknown>)['detail']
}

function parseRetryAfter(headers: unknown): number | null {
  if (typeof headers !== 'object' || headers === null) {
    return null
  }
  const raw = (headers as Record<string, unknown>)['retry-after']
  if (typeof raw !== 'string' || raw.trim() === '') {
    return null
  }
  const seconds = Number.parseFloat(raw)
  return Number.isFinite(seconds) ? seconds : null
}

function statusFallback(status: number): string {
  if (status === 401) return 'Invalid username or password.'
  if (status === 403) return 'You do not have permission to perform this action.'
  if (status === 404) return 'The requested resource was not found.'
  if (status === 409) return 'The request conflicts with the current state.'
  if (status === 422) return 'The request contains invalid values.'
  if (status === 429) return 'Too many requests. Please wait and try again.'
  if (status >= 500) return 'The API could not complete the request. Please try again.'
  return `Request failed with status ${status}.`
}

export class ApiError extends Error {
  readonly status: number | null
  readonly detail: string
  readonly detailData: unknown
  readonly retryAfterSeconds: number | null
  readonly mfaRequired: boolean

  constructor(
    message: string,
    options: {
      status?: number | null
      detail?: string
      detailData?: unknown
      retryAfterSeconds?: number | null
      mfaRequired?: boolean
    } = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status ?? null
    this.detail = options.detail?.trim() || message
    this.detailData = options.detailData ?? null
    this.retryAfterSeconds = options.retryAfterSeconds ?? null
    this.mfaRequired = options.mfaRequired ?? false
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError
}

/** Human-readable message for a caught query/mutation error. */
export function apiErrorMessage(value: unknown): string {
  if (isApiError(value)) {
    return value.detail.trim() || 'Unexpected error while talking to the API.'
  }
  if (value instanceof Error) {
    return value.message.trim() || 'Unexpected error while talking to the API.'
  }
  return 'Unexpected error while talking to the API.'
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) {
    return error
  }
  if (axios.isAxiosError(error)) {
    const response = error.response
    if (response) {
      const detailData = extractDetailData(response.data)
      const extracted = detailText(detailData)?.trim()
      const detail = extracted || statusFallback(response.status)
      const headerValue = response.headers['x-yasmina-mfa-required']
      const mfaRequired =
        typeof headerValue === 'string' && headerValue.toLowerCase() === 'true'
      return new ApiError(detail, {
        status: response.status,
        detail,
        detailData,
        retryAfterSeconds: parseRetryAfter(response.headers),
        mfaRequired,
      })
    }
    return new ApiError(
      error.code === 'ECONNABORTED'
        ? 'The API did not respond in time. Please try again.'
        : 'Cannot reach the Yasmina API. Check that the backend is running.',
    )
  }
  if (error instanceof Error) {
    return new ApiError(error.message)
  }
  return new ApiError('Unexpected error while talking to the API.')
}
