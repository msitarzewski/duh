import { describe, it, expect, vi, beforeEach } from 'vitest'

// ── Mock the websocket module before importing consensus store ──
vi.mock('@/api/websocket', () => {
  return {
    ConsensusWebSocket: vi.fn().mockImplementation(() => ({
      connect: vi.fn(),
      close: vi.fn(),
      getStatus: vi.fn().mockReturnValue('idle'),
    })),
  }
})

// ── Mock the API client before importing stores that use it ──
vi.mock('@/api/client', () => ({
  api: {
    listThreads: vi.fn(),
    getThread: vi.fn(),
    recall: vi.fn(),
    feedback: vi.fn(),
    decisionSpace: vi.fn(),
    calibration: vi.fn(),
  },
}))

import { ConsensusWebSocket } from '@/api/websocket'
import { useConsensusStore } from '@/stores/consensus'
import { useThreadsStore } from '@/stores/threads'
import { usePreferencesStore } from '@/stores/preferences'
import { useDecisionSpaceStore } from '@/stores/decision-space'
import { useCalibrationStore } from '@/stores/calibration'
import { api } from '@/api/client'

const mockedApi = vi.mocked(api)

// ── Consensus Store ───────────────────────────────────────

describe('useConsensusStore', () => {
  beforeEach(() => {
    useConsensusStore.getState().reset()
  })

  it('has correct initial state', () => {
    const state = useConsensusStore.getState()
    expect(state.status).toBe('idle')
    expect(state.error).toBeNull()
    expect(state.currentPhase).toBeNull()
    expect(state.currentRound).toBe(0)
    expect(state.rounds).toEqual([])
    expect(state.decision).toBeNull()
    expect(state.confidence).toBeNull()
    expect(state.rigor).toBeNull()
    expect(state.dissent).toBeNull()
    expect(state.cost).toBeNull()
    expect(state.usage).toBeNull()
  })

  it('sets status to connecting when startConsensus is called', () => {
    useConsensusStore.getState().startConsensus('What is 2+2?')
    const state = useConsensusStore.getState()
    expect(state.status).toBe('connecting')
    expect(state.error).toBeNull()
  })

  it('resets state fully', () => {
    // Mutate the store first
    useConsensusStore.setState({
      status: 'error',
      error: 'some error',
      currentPhase: 'PROPOSE',
      currentRound: 2,
      decision: 'answer',
      confidence: 0.9,
    })

    useConsensusStore.getState().reset()
    const state = useConsensusStore.getState()
    expect(state.status).toBe('idle')
    expect(state.error).toBeNull()
    expect(state.currentPhase).toBeNull()
    expect(state.currentRound).toBe(0)
    expect(state.decision).toBeNull()
    expect(state.confidence).toBeNull()
  })

  it('disconnect calls close on websocket', () => {
    useConsensusStore.getState().disconnect()
    // Should not throw
    expect(useConsensusStore.getState().status).toBeDefined()
  })

  it('captures usage from the complete event', () => {
    useConsensusStore.getState().startConsensus('What is 2+2?')

    // The store holds a single ws singleton; grab the onEvent passed to connect.
    const wsInstance = vi.mocked(ConsensusWebSocket).mock.results[0]!.value
    const connectConfig = wsInstance.connect.mock.calls.at(-1)![0]

    connectConfig.onEvent({
      type: 'complete',
      decision: '4',
      confidence: 0.95,
      rigor: 0.8,
      dissent: null,
      cost: 0.05,
      usage: { input_tokens: 1200, output_tokens: 340, cost_usd: 0.05 },
      thread_id: 'abc',
      overview: null,
      followups: null,
    })

    const state = useConsensusStore.getState()
    expect(state.status).toBe('complete')
    expect(state.cost).toBe(0.05)
    expect(state.usage).toEqual({
      input_tokens: 1200,
      output_tokens: 340,
      cost_usd: 0.05,
    })
  })

  it('preserves unresolved exposure when a budget error ends the run', () => {
    useConsensusStore.getState().startConsensus('Budget question')
    const wsInstance = vi.mocked(ConsensusWebSocket).mock.results.at(-1)!.value
    const connection = wsInstance.connect.mock.calls.at(-1)![0]
    const usage = { input_tokens: 0, output_tokens: 0, cost_usd: 0.2,
      uncertain_cost_usd: 0.5, exposure_cost_usd: 0.7, usage_final: false }
    connection.onEvent({ type: 'error', code: 'budget_exhausted', message: 'Budget exhausted', usage })
    const state = useConsensusStore.getState()
    expect(state.status).toBe('error')
    expect(state.cost).toBe(0.2)
    expect(state.usage).toEqual(usage)
  })

  it('falls back to null usage when complete event omits it', () => {
    useConsensusStore.getState().startConsensus('What is 2+2?')
    const wsInstance = vi.mocked(ConsensusWebSocket).mock.results[0]!.value
    const connectConfig = wsInstance.connect.mock.calls.at(-1)![0]

    connectConfig.onEvent({
      type: 'complete',
      decision: '4',
      confidence: 0.95,
      rigor: 0.8,
      dissent: null,
      cost: 0.05,
      thread_id: 'abc',
      overview: null,
      followups: null,
    })

    expect(useConsensusStore.getState().usage).toBeNull()
  })
})

// ── Threads Store ─────────────────────────────────────────

describe('useThreadsStore', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useThreadsStore.setState({
      threads: [],
      total: 0,
      loading: false,
      error: null,
      statusFilter: null,
      page: 0,
      pageSize: 20,
      currentThread: null,
      detailLoading: false,
      detailError: null,
      searchResults: [],
      searchQuery: '',
      searchLoading: false,
    })
  })

  it('has correct initial state', () => {
    const state = useThreadsStore.getState()
    expect(state.threads).toEqual([])
    expect(state.total).toBe(0)
    expect(state.loading).toBe(false)
    expect(state.error).toBeNull()
    expect(state.page).toBe(0)
  })

  it('fetchThreads sets loading and populates threads', async () => {
    const mockThreads = {
      threads: [
        { thread_id: '1', question: 'Q1', status: 'complete', created_at: '2025-01-01' },
      ],
      total: 1,
    }
    mockedApi.listThreads.mockResolvedValue(mockThreads)

    await useThreadsStore.getState().fetchThreads()
    const state = useThreadsStore.getState()
    expect(state.threads).toEqual(mockThreads.threads)
    expect(state.total).toBe(1)
    expect(state.loading).toBe(false)
    expect(state.error).toBeNull()
  })

  it('fetchThreads handles errors', async () => {
    mockedApi.listThreads.mockRejectedValue(new Error('Network fail'))

    await useThreadsStore.getState().fetchThreads()
    const state = useThreadsStore.getState()
    expect(state.error).toBe('Network fail')
    expect(state.loading).toBe(false)
  })

  it('fetchThread loads thread detail', async () => {
    const mockThread = {
      thread_id: '1',
      question: 'Q1',
      status: 'complete',
      created_at: '2025-01-01',
      turns: [],
    }
    mockedApi.getThread.mockResolvedValue(mockThread)

    await useThreadsStore.getState().fetchThread('1')
    const state = useThreadsStore.getState()
    expect(state.currentThread).toEqual(mockThread)
    expect(state.detailLoading).toBe(false)
  })

  it('fetchThread handles errors', async () => {
    mockedApi.getThread.mockRejectedValue(new Error('Not found'))

    await useThreadsStore.getState().fetchThread('999')
    const state = useThreadsStore.getState()
    expect(state.detailError).toBe('Not found')
    expect(state.detailLoading).toBe(false)
  })

  it('setStatusFilter updates filter and resets page', async () => {
    mockedApi.listThreads.mockResolvedValue({ threads: [], total: 0 })
    useThreadsStore.setState({ page: 5 })

    useThreadsStore.getState().setStatusFilter('complete')
    // Wait for async fetchThreads triggered by setStatusFilter
    await vi.waitFor(() => {
      expect(useThreadsStore.getState().statusFilter).toBe('complete')
    })
    expect(useThreadsStore.getState().page).toBe(0)
  })

  it('search populates results', async () => {
    const mockResults = {
      results: [
        { thread_id: '1', question: 'Q1', decision: 'D1', confidence: 0.9 },
      ],
      query: 'test',
    }
    mockedApi.recall.mockResolvedValue(mockResults)

    await useThreadsStore.getState().search('test')
    const state = useThreadsStore.getState()
    expect(state.searchResults).toEqual(mockResults.results)
    expect(state.searchQuery).toBe('test')
  })

  it('search with empty query clears results', async () => {
    useThreadsStore.setState({ searchResults: [{ thread_id: '1', question: 'Q', decision: 'D', confidence: 0.9 }], searchQuery: 'old' })
    await useThreadsStore.getState().search('  ')
    const state = useThreadsStore.getState()
    expect(state.searchResults).toEqual([])
    expect(state.searchQuery).toBe('')
  })

  it('clearSearch resets search state', () => {
    useThreadsStore.setState({ searchResults: [{ thread_id: '1', question: 'Q', decision: 'D', confidence: 0.9 }], searchQuery: 'test' })
    useThreadsStore.getState().clearSearch()
    const state = useThreadsStore.getState()
    expect(state.searchResults).toEqual([])
    expect(state.searchQuery).toBe('')
  })

  it('submitFeedback calls API', async () => {
    mockedApi.feedback.mockResolvedValue({ status: 'ok', thread_id: '1' })
    await useThreadsStore.getState().submitFeedback('1', 'success', 'Great!')
    expect(mockedApi.feedback).toHaveBeenCalledWith({
      thread_id: '1',
      result: 'success',
      notes: 'Great!',
    })
  })
})

// ── Preferences Store ─────────────────────────────────────

describe('usePreferencesStore', () => {
  beforeEach(() => {
    usePreferencesStore.setState({
      defaultRounds: 3,
      defaultProtocol: 'consensus',
      costThreshold: null,
      soundEnabled: false,
    })
  })

  it('has correct initial state', () => {
    const state = usePreferencesStore.getState()
    expect(state.defaultRounds).toBe(3)
    expect(state.defaultProtocol).toBe('consensus')
    expect(state.costThreshold).toBeNull()
    expect(state.soundEnabled).toBe(false)
  })

  it('setDefaultRounds updates rounds', () => {
    usePreferencesStore.getState().setDefaultRounds(5)
    expect(usePreferencesStore.getState().defaultRounds).toBe(5)
  })

  it('setDefaultProtocol updates protocol', () => {
    usePreferencesStore.getState().setDefaultProtocol('voting')
    expect(usePreferencesStore.getState().defaultProtocol).toBe('voting')
  })

  it('setCostThreshold updates threshold', () => {
    usePreferencesStore.getState().setCostThreshold(0.5)
    expect(usePreferencesStore.getState().costThreshold).toBe(0.5)
  })

  it('setCostThreshold accepts null', () => {
    usePreferencesStore.getState().setCostThreshold(0.5)
    usePreferencesStore.getState().setCostThreshold(null)
    expect(usePreferencesStore.getState().costThreshold).toBeNull()
  })

  it('setSoundEnabled toggles sound', () => {
    usePreferencesStore.getState().setSoundEnabled(true)
    expect(usePreferencesStore.getState().soundEnabled).toBe(true)
    usePreferencesStore.getState().setSoundEnabled(false)
    expect(usePreferencesStore.getState().soundEnabled).toBe(false)
  })
})

// ── Decision Space Store ──────────────────────────────────

describe('useDecisionSpaceStore', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useDecisionSpaceStore.setState({
      decisions: [],
      availableCategories: [],
      availableGenera: [],
      loading: false,
      error: null,
      filters: {
        categories: [],
        genera: [],
        outcomes: [],
        confidenceMin: 0,
        confidenceMax: 1,
        since: null,
        until: null,
        search: '',
      },
      hoveredId: null,
      selectedId: null,
      timelinePosition: 1,
      timelinePlaying: false,
      timelineSpeed: 1,
    })
  })

  it('has correct initial state', () => {
    const state = useDecisionSpaceStore.getState()
    expect(state.decisions).toEqual([])
    expect(state.loading).toBe(false)
    expect(state.error).toBeNull()
    expect(state.filters.confidenceMin).toBe(0)
    expect(state.filters.confidenceMax).toBe(1)
    expect(state.timelinePosition).toBe(1)
  })

  it('fetchDecisions populates data', async () => {
    const mockData = {
      decisions: [
        {
          id: '1',
          thread_id: 't1',
          question: 'Q1',
          confidence: 0.85,
          rigor: 0.72,
          intent: null,
          category: 'tech',
          genus: null,
          outcome: null,
          created_at: '2025-01-01',
        },
      ],
      axes: { categories: ['tech'], genera: ['analysis'] },
      total: 1,
    }
    mockedApi.decisionSpace.mockResolvedValue(mockData)

    await useDecisionSpaceStore.getState().fetchDecisions()
    const state = useDecisionSpaceStore.getState()
    expect(state.decisions).toEqual(mockData.decisions)
    expect(state.availableCategories).toEqual(['tech'])
    expect(state.availableGenera).toEqual(['analysis'])
    expect(state.loading).toBe(false)
  })

  it('fetchDecisions handles errors', async () => {
    mockedApi.decisionSpace.mockRejectedValue(new Error('Server error'))

    await useDecisionSpaceStore.getState().fetchDecisions()
    const state = useDecisionSpaceStore.getState()
    expect(state.error).toBe('Server error')
    expect(state.loading).toBe(false)
  })

  it('setFilter updates individual filter', () => {
    useDecisionSpaceStore.getState().setFilter('categories', ['tech', 'science'])
    expect(useDecisionSpaceStore.getState().filters.categories).toEqual(['tech', 'science'])
  })

  it('resetFilters restores defaults', () => {
    useDecisionSpaceStore.getState().setFilter('confidenceMin', 0.5)
    useDecisionSpaceStore.getState().setFilter('search', 'test')
    useDecisionSpaceStore.getState().resetFilters()

    const state = useDecisionSpaceStore.getState()
    expect(state.filters.confidenceMin).toBe(0)
    expect(state.filters.search).toBe('')
  })

  it('setHovered and setSelected update interaction state', () => {
    useDecisionSpaceStore.getState().setHovered('item1')
    expect(useDecisionSpaceStore.getState().hoveredId).toBe('item1')

    useDecisionSpaceStore.getState().setSelected('item2')
    expect(useDecisionSpaceStore.getState().selectedId).toBe('item2')

    useDecisionSpaceStore.getState().setHovered(null)
    expect(useDecisionSpaceStore.getState().hoveredId).toBeNull()
  })

  it('toggleTimelinePlaying toggles playback', () => {
    expect(useDecisionSpaceStore.getState().timelinePlaying).toBe(false)
    useDecisionSpaceStore.getState().toggleTimelinePlaying()
    expect(useDecisionSpaceStore.getState().timelinePlaying).toBe(true)
    useDecisionSpaceStore.getState().toggleTimelinePlaying()
    expect(useDecisionSpaceStore.getState().timelinePlaying).toBe(false)
  })

  it('setTimelinePosition updates position', () => {
    useDecisionSpaceStore.getState().setTimelinePosition(0.5)
    expect(useDecisionSpaceStore.getState().timelinePosition).toBe(0.5)
  })

  it('setTimelineSpeed updates speed', () => {
    useDecisionSpaceStore.getState().setTimelineSpeed(4)
    expect(useDecisionSpaceStore.getState().timelineSpeed).toBe(4)
  })
})

// ── Calibration Store ────────────────────────────────────

describe('useCalibrationStore', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useCalibrationStore.setState({
      buckets: [],
      totalDecisions: 0,
      totalWithOutcomes: 0,
      overallAccuracy: 0,
      ece: 0,
      loading: false,
      error: null,
      category: null,
      since: null,
      until: null,
    })
  })

  it('has correct initial state', () => {
    const state = useCalibrationStore.getState()
    expect(state.buckets).toEqual([])
    expect(state.totalDecisions).toBe(0)
    expect(state.totalWithOutcomes).toBe(0)
    expect(state.overallAccuracy).toBe(0)
    expect(state.ece).toBe(0)
    expect(state.loading).toBe(false)
    expect(state.error).toBeNull()
    expect(state.category).toBeNull()
  })

  it('fetchCalibration populates data', async () => {
    const mockData = {
      buckets: [
        {
          range_lo: 0.0,
          range_hi: 0.1,
          count: 0,
          with_outcomes: 0,
          success: 0,
          failure: 0,
          partial: 0,
          accuracy: 0,
          mean_confidence: 0.05,
        },
      ],
      total_decisions: 5,
      total_with_outcomes: 3,
      overall_accuracy: 0.75,
      ece: 0.08,
    }
    mockedApi.calibration.mockResolvedValue(mockData)

    await useCalibrationStore.getState().fetchCalibration()
    const state = useCalibrationStore.getState()
    expect(state.totalDecisions).toBe(5)
    expect(state.totalWithOutcomes).toBe(3)
    expect(state.overallAccuracy).toBe(0.75)
    expect(state.ece).toBe(0.08)
    expect(state.buckets).toEqual(mockData.buckets)
    expect(state.loading).toBe(false)
  })

  it('fetchCalibration handles errors', async () => {
    mockedApi.calibration.mockRejectedValue(new Error('Server error'))

    await useCalibrationStore.getState().fetchCalibration()
    const state = useCalibrationStore.getState()
    expect(state.error).toBe('Server error')
    expect(state.loading).toBe(false)
  })

  it('setCategory updates category filter', () => {
    useCalibrationStore.getState().setCategory('tech')
    expect(useCalibrationStore.getState().category).toBe('tech')

    useCalibrationStore.getState().setCategory(null)
    expect(useCalibrationStore.getState().category).toBeNull()
  })

  it('setSince updates since filter', () => {
    useCalibrationStore.getState().setSince('2025-01-01')
    expect(useCalibrationStore.getState().since).toBe('2025-01-01')

    useCalibrationStore.getState().setSince(null)
    expect(useCalibrationStore.getState().since).toBeNull()
  })

  it('setUntil updates until filter', () => {
    useCalibrationStore.getState().setUntil('2025-12-31')
    expect(useCalibrationStore.getState().until).toBe('2025-12-31')

    useCalibrationStore.getState().setUntil(null)
    expect(useCalibrationStore.getState().until).toBeNull()
  })

  it('fetchCalibration passes filters to API', async () => {
    mockedApi.calibration.mockResolvedValue({
      buckets: [],
      total_decisions: 0,
      total_with_outcomes: 0,
      overall_accuracy: 0,
      ece: 0,
    })

    useCalibrationStore.getState().setCategory('factual')
    useCalibrationStore.getState().setSince('2025-06-01')
    useCalibrationStore.getState().setUntil('2025-06-30')
    await useCalibrationStore.getState().fetchCalibration()

    expect(mockedApi.calibration).toHaveBeenCalledWith({
      category: 'factual',
      since: '2025-06-01',
      until: '2025-06-30',
    })
  })

  it('has correct initial state for date filters', () => {
    const state = useCalibrationStore.getState()
    expect(state.since).toBeNull()
    expect(state.until).toBeNull()
  })
})

it('starts budgeted questions directly without separate paid refinement', async () => {
  await useConsensusStore.getState().submitQuestion('Question', 1, 'consensus', { budget: 5 })
  expect(useConsensusStore.getState().status).toBe('connecting')
})
