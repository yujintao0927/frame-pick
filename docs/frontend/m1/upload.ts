// Synthetic transport boundary for backend 256e282.
export type UploadState = 'open' | 'uploaded' | 'probing' | 'ready' | 'probe_failed' | 'integrity_failed'
export type Job = {
  jobId: string
  uploadId: string
  seq: number
  state: 'queued' | 'running' | 'failed' | 'succeeded'
  stage: 'assemble' | 'probe'
  uploadState: UploadState
  assetId?: string
  error?: {code: string, retryable: boolean, message: string, requestId: string}
}
export type View = {
  uploadId: string
  jobId?: string
  seq: number
  file: UploadState
  job?: Job['state']
  assetId?: string
  error?: Job['error']
  reconnect?: boolean
}

export function session(data: {uploadId: string, state: UploadState, jobId?: string, assetId?: string} |
  {state:'ready', assetId:string, uploadId?:never, jobId?:never}): View {
  return {
    uploadId: data.uploadId ?? '', file: data.state, jobId: data.jobId,
    seq: -1, assetId: data.state === 'ready' ? data.assetId : undefined
  }
}

// Import success grants a reference only. Full decoding is a separate check.
export function canUse(v: View) {
  return !v.reconnect && v.file === 'ready' && typeof v.assetId === 'string' &&
    v.assetId.length > 0 && (!v.job || v.job === 'succeeded')
}

export type Verification = {
  assetId: string
  stage: 'verify'
  state: 'pending' | 'running' | 'failed' | 'succeeded'
  usable: boolean
  error?: Job['error']
}

type Reference = {view: View, verification?: Verification}
// Local request generation, independent of SSE job sequence numbers.
export type CheckedAsset = Reference & {request: number}

export function acceptVerification(current: CheckedAsset, request: number, result: Verification): CheckedAsset {
  if (current.request !== request || !canUse(current.view) ||
      current.view.assetId !== result.assetId || result.stage !== 'verify') return current
  return {...current, verification:result}
}

export function canProcess(view: View, result?: Verification) {
  return canUse(view) && result?.assetId === view.assetId && result?.stage === 'verify' &&
    result.state === 'succeeded' && result.usable === true && !('error' in result)
}

export function canExport(references: Reference[]) {
  return references.length > 0 && references.every(({view, verification}) => canProcess(view, verification))
}

export function canRetry(v: View) {
  return !v.reconnect && v.file === 'probe_failed' && v.job === 'failed' &&
    v.error?.code === 'PROBE_UNAVAILABLE' && v.error.retryable
}

export function retry(v: View, jobId: string): View {
  if (!canRetry(v) || !jobId || jobId === v.jobId) return v
  return {...session({uploadId:v.uploadId, state:'probing', jobId}), job:'queued'}
}

export function receive(v: View, e: Job, snapshot = false): View {
  if (v.uploadId !== e.uploadId || v.jobId !== e.jobId) return v
  if (e.seq < v.seq || (!snapshot && e.seq === v.seq)) return v
  if (!snapshot && (v.reconnect || (v.seq >= 0 && e.seq !== v.seq + 1))) {
    return {...v, reconnect:true}
  }
  return {
    uploadId:e.uploadId, jobId:e.jobId, seq:e.seq, job:e.state, file:e.uploadState,
    assetId:e.uploadState === 'ready' && e.state === 'succeeded' && e.stage === 'probe' &&
      !('error' in e) && typeof e.assetId === 'string' && e.assetId ? e.assetId : undefined,
    error:e.error
  }
}
