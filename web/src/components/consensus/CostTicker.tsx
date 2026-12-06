interface CostTickerUsage {
  input_tokens: number
  output_tokens: number
  uncertain_cost_usd?: number | null
}

export function CostTicker({
  cost,
  usage,
}: {
  cost: number | null
  usage?: CostTickerUsage | null
}) {
  const hasUsage =
    !!usage && (usage.input_tokens > 0 || usage.output_tokens > 0)

  const unresolved = typeof usage?.uncertain_cost_usd === 'number' &&
    Number.isFinite(usage.uncertain_cost_usd) && usage.uncertain_cost_usd > 0
    ? usage.uncertain_cost_usd : 0

  if (cost === null && !hasUsage && unresolved === 0) return null

  return (
    <span className="inline-flex items-center gap-2 font-mono text-xs text-[var(--color-text-dim)]">
      {cost !== null && (
        <span className="inline-flex items-center gap-1">
          <span className="text-[var(--color-amber)]">$</span>
          <span>{cost.toFixed(4)}</span>
        </span>
      )}
      {unresolved > 0 && (
        <span className="text-[var(--color-amber)]" title="Unresolved requests may add up to this amount. Confirmed cost is shown separately.">
          {`Up to $${unresolved.toFixed(4)} unresolved`}
        </span>
      )}
      {hasUsage && (
        <span className="inline-flex items-center gap-2" title="Input / output tokens">
          <span>↑{usage!.input_tokens.toLocaleString()}</span>
          <span>↓{usage!.output_tokens.toLocaleString()}</span>
        </span>
      )}
    </span>
  )
}
