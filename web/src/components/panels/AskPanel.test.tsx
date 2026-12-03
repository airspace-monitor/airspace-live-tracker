import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { AskPanel } from './AskPanel'

const mockPostJson = vi.fn()

vi.mock('../../api/client', async () => {
  const actual = await vi.importActual<typeof import('../../api/client')>('../../api/client')
  return {
    ...actual,
    postJson: (...args: unknown[]) => mockPostJson(...args),
  }
})

describe('AskPanel', () => {
  it('submits a question and renders answer, SQL and result rows', async () => {
    mockPostJson.mockResolvedValueOnce({
      answer_md: '**Austrian Airlines** leads with 42 flights.',
      sql: 'SELECT airline_name, count(*) AS n FROM llm.v_flights GROUP BY 1 LIMIT 1',
      columns: ['airline_name', 'n'],
      rows: [['Austrian Airlines', 42]],
      latency_ms: 1200,
    })

    render(<AskPanel />)

    fireEvent.change(screen.getByLabelText('Question'), {
      target: { value: 'Top airline?' },
    })
    expect(screen.getByText('12/500')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))

    await waitFor(() => {
      expect(screen.getByText('Show SQL (1 row)')).toBeInTheDocument()
    })
    expect(screen.getByText('42')).toBeInTheDocument()
    expect(screen.getByText(/SELECT airline_name/)).toBeInTheDocument()
    expect(screen.queryByText('Try asking')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(screen.getByText('Try asking')).toBeInTheDocument()
  })

  it('shows the rate-limit message on 429', async () => {
    mockPostJson.mockRejectedValueOnce(new ApiError(429, 'rate limited', 'rate_limited'))

    render(<AskPanel />)

    fireEvent.click(screen.getByRole('button', { name: 'How many aircraft are airborne right now?' }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Limit reached, try again later')
    })
  })
})
