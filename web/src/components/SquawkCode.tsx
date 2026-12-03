import { eventExplanation } from '../lib/eventInfo'
import { squawkMeaning } from '../lib/squawks'
import { HoverTip } from './HoverTip'

interface SquawkCodeProps {
  code: string
}

/**
 * The number of an emergency squawk code, with its meaning and trigger rule on hover or focus.
 */
export function SquawkCode({ code }: SquawkCodeProps) {
  const meaning = squawkMeaning(code)
  if (!meaning) return <span className="font-mono">{code}</span>

  const explanation = eventExplanation(`squawk_${code}`)
  return (
    <HoverTip
      title={`Squawk ${code}`}
      body={meaning}
      detail={explanation?.trigger}
      className="font-mono"
    >
      {code}
    </HoverTip>
  )
}
