/** Share setup and index work while keeping cancellation local to each waiting tool call. */
export function createOperations(ctx) {
  const active = new Map()
  ctx.effect(() => () => {
    for (const entry of active.values()) entry.controller.abort()
  }, 'codegraph: pending operations')

  return async function run(key, label, exec, work) {
    exec?.signal?.throwIfAborted()
    let entry = active.get(key)
    if (entry?.controller.signal.aborted) {
      await entry.result.catch(() => {})
      return run(key, label, exec, work)
    }
    if (!entry) {
      const controller = new AbortController()
      entry = { controller, waiters: 0, result: undefined, settled: false }
      const current = entry
      const result = Promise.withResolvers()
      entry.result = result.promise
      active.set(key, entry)
      const finish = () => {
        current.settled = true
        if (active.get(key) === current) active.delete(key)
      }
      const start = progress => Promise.resolve().then(() => {
        controller.signal.throwIfAborted()
        return work(controller.signal, progress)
      }).then(value => {
        finish()
        result.resolve(value)
        return { status: 'completed' }
      }, error => {
        finish()
        result.reject(error)
        return { status: controller.signal.aborted ? 'killed' : 'failed', detail: error.message }
      })

      const jobs = ctx.get?.('jobs')
      if (jobs && exec?.agent?.id) {
        try {
          jobs.start({
            kind: 'codegraph',
            label,
            owner: exec.agent.id,
            ...(exec.callId && { toolCall: { callId: exec.callId, rootCallId: exec.rootCallId ?? exec.callId } }),
            run(handle) {
              return { cancel: () => controller.abort(), done: start(line => handle.updateProgress(line)) }
            },
          })
        } catch {
          // Headless presets may not expose a job controller for this session.
          void start(() => {})
        }
      } else {
        void start(() => {})
      }
    }

    // Both aborts and completion release the waiter. Stop the work when the last caller leaves.
    const signal = exec?.signal
    let aborted
    entry.waiters++
    try {
      if (!signal) return await entry.result
      const cancelled = new Promise((_, reject) => {
        aborted = () => reject(signal.reason)
        signal.addEventListener('abort', aborted, { once: true })
        if (signal.aborted) aborted()
      })
      return await Promise.race([entry.result, cancelled])
    } finally {
      if (aborted) signal.removeEventListener('abort', aborted)
      entry.waiters--
      if (!entry.waiters && !entry.settled) entry.controller.abort()
    }
  }
}
