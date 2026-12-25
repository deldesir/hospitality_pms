/**
 * Values the server stores, shown in the reader's language.
 *
 * The value itself never changes: it is what the server compares and what a form sends back.
 * A language without a word for it shows it as stored.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

import * as housekeeping from '@/resources/housekeeping'
import { setLocale, tv } from '@/utils/i18n'

import { flush, mountOperational, resetStores, stubProperty, stubSession } from './helpers'

const { board } = vi.hoisted(() => ({ board: { data: null, loading: false, error: null, fetch: vi.fn() } }))

vi.mock('@/resources/housekeeping', async (importOriginal) => ({
  ...(await importOriginal()),
  housekeepingBoardResource: () => board,
}))

const { default: Housekeeping } = await import('@/pages/Housekeeping.vue')

afterEach(() => setLocale('en'))

describe('the word for a stored value', () => {
  it('follows the language and falls back to the value', () => {
    expect(tv('Departure Clean')).toBe('Departure Clean')
    setLocale('fr')
    expect(tv('Departure Clean')).toBe('Nettoyage de départ')
    expect(tv('Unresolved Arrival')).toBe('Arrivée non résolue')
    expect(tv('Something new')).toBe('Something new')
    expect(tv(undefined)).toBeUndefined()
    setLocale('ar')
    expect(tv('Departure Clean')).toBe('Departure Clean')
  })

  it('has a French word for every housekeeping status, type and priority', () => {
    setLocale('fr')
    const values = [...Object.keys(housekeeping.TASK_STATUS_THEME), ...housekeeping.TASK_TYPES, ...housekeeping.TASK_PRIORITIES]
    const sameWordInFrench = ['Inspection']
    expect(values.filter((value) => tv(value) === value && !sameWordInFrench.includes(value))).toEqual([])
  })
})

describe('the housekeeping board in French', () => {
  it('shows the words and keeps the stored values', async () => {
    resetStores()
    stubProperty()
    stubSession(['Housekeeping Supervisor'])
    setLocale('fr')
    const task = { name: 'T-1', room: '102', task_type: 'Departure Clean', priority: 'High', task_status: 'Assigned' }
    board.data = { tasks: [task], summary: {} }

    const wrapper = await mountOperational(Housekeeping)
    await flush()

    for (const word of ['Nettoyage de départ', 'Haute', 'Attribuée']) expect(wrapper.text()).toContain(word)
    for (const stored of ['Departure Clean', 'High', 'Assigned']) expect(wrapper.text()).not.toContain(stored)
    expect(task).toMatchObject({ task_type: 'Departure Clean', priority: 'High', task_status: 'Assigned' })
  })
})
