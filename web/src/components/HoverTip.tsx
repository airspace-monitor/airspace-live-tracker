import { type ReactNode, useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

interface HoverTipProps {
  /** Trigger content shown inline. */
  children: ReactNode
  /** Tooltip title shown in bold at the top of the popover. */
  title: string
  /** Main explanation paragraph. */
  body: string
  /** Optional second section explaining why/how it was triggered. */
  detail?: string
  /** Optional label for the detail line (default: "Triggered when"). */
  detailLabel?: string
  /** Show a subtle inline indicator icon next to the trigger. */
  showIndicator?: boolean
  /** Extra classes for the inline trigger span. */
  className?: string
  /** Optional width in pixels for positioning clamp (default 272). */
  width?: number
}

/**
 * Portal-rendered hover/focus tooltip with a subtle dotted underline and info indicator,
 * so scroll containers (EventsPanel, AircraftCard) never clip the explanation.
 */
export function HoverTip({
  children,
  title,
  body,
  detail,
  detailLabel = 'Triggered when',
  showIndicator = true,
  className = '',
  width = 272,
}: HoverTipProps) {
  const id = useId()
  const triggerRef = useRef<HTMLSpanElement>(null)
  const [position, setPosition] = useState<{ top: number; left: number; above: boolean } | null>(
    null,
  )

  useEffect(() => {
    if (!position) return
    const hideOnScroll = () => setPosition(null)
    window.addEventListener('scroll', hideOnScroll, true)
    return () => window.removeEventListener('scroll', hideOnScroll, true)
  }, [position])

  const show = () => {
    const rect = triggerRef.current?.getBoundingClientRect()
    if (!rect) return
    const left = Math.min(Math.max(8, rect.left - 8), window.innerWidth - width - 8)
    const estimatedHeight = detail ? 148 : 88
    const above = rect.bottom + estimatedHeight > window.innerHeight && rect.top > estimatedHeight
    const top = above ? rect.top - 8 : rect.bottom + 6
    setPosition({ top, left, above })
  }

  const hide = () => setPosition(null)

  return (
    <span
      ref={triggerRef}
      tabIndex={0}
      aria-describedby={id}
      onMouseEnter={show}
      onMouseLeave={hide}
      onFocus={show}
      onBlur={hide}
      onKeyDown={(event) => {
        if (event.key === 'Escape') hide()
      }}
      className={`group/tip inline-flex cursor-help items-center gap-1 rounded-sm underline decoration-dotted decoration-muted/60 underline-offset-2 transition-colors hover:text-text hover:decoration-accent focus-visible:text-text focus-visible:outline focus-visible:outline-1 focus-visible:outline-accent ${className}`}
    >
      <span>{children}</span>
      {showIndicator ? (
        <span
          aria-hidden="true"
          className="inline-flex h-3 w-3 shrink-0 items-center justify-center rounded-full border border-muted/50 font-mono text-[8px] font-semibold leading-none normal-case text-muted transition-colors group-hover/tip:border-accent group-hover/tip:text-accent"
        >
          i
        </span>
      ) : null}

      {position ? (
        createPortal(
          <span
            role="tooltip"
            id={id}
            style={{
              top: position.top,
              left: position.left,
              width,
              transform: position.above ? 'translateY(-100%)' : undefined,
            }}
            className="pointer-events-none fixed z-50 block rounded-md border border-border bg-bg px-3 py-2 text-[11px] font-normal leading-relaxed tracking-normal normal-case text-text shadow-2xl"
          >
            <span className="block font-semibold text-text">{title}</span>
            <span className="mt-0.5 block text-muted">{body}</span>
            {detail ? (
              <span className="mt-1.5 block border-t border-border/70 pt-1.5 text-[10px] leading-snug text-muted">
                <span className="font-mono uppercase tracking-wider text-accent">
                  {detailLabel}:{' '}
                </span>
                {detail}
              </span>
            ) : null}
          </span>,
          document.body,
        )
      ) : (
        <span id={id} className="sr-only">
          {title}: {body}
          {detail ? ` ${detailLabel}: ${detail}` : ''}
        </span>
      )}
    </span>
  )
}
