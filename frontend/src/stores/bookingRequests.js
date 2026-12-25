/**
 * Booking requests that wait for the reception, for the menu and the signal.
 *
 * Not part of `workload`, on purpose. Those counts are as fresh as the last
 * dashboard load, which is enough for a prompt to go and look; here a guest is
 * waiting and the request expires in minutes, so this one is asked again every
 * half minute from whatever page is open.
 */
import { computed, reactive } from 'vue'

import { pendingBookingRequestsResource } from '@/resources/bookingRequests'
import { property } from '@/stores/property'
import { playChime } from '@/utils/chime'

const POLL_INTERVAL_MS = 30_000

/** Kept by the browser, so a reload does not announce again what was seen or heard. */
const SEEN_KEY = 'hpms:booking-requests-seen'
const HEARD_KEY = 'hpms:booking-requests-heard'
const SOUND_KEY = 'hpms:booking-requests-sound'

/** More than can ever wait at once, and few enough to stay small. */
const REMEMBERED = 100

const nothing = () => ({ count: 0, newest: null })

const state = reactive({
  ...nothing(),
  /** Requests whose signal somebody has closed, or that were read on their page. */
  seen: recall(SEEN_KEY, []),
  sound: recall(SOUND_KEY, true),
})

const pending = pendingBookingRequestsResource()

let timer = null

/** Requests this page has rung for, for a browser that refuses storage. */
let heardHere = []

export const bookingRequests = {
  state,

  /** Nothing to show is `null`, not `0`, as for every badge of the menu. */
  badge: computed(() => (state.count > 0 ? state.count : null)),

  /** The last request received, until somebody has seen it. */
  unseen: computed(() => (state.newest && !state.seen.includes(state.newest.name) ? state.newest : null)),

  markSeen(...names) {
    state.seen = [...new Set([...state.seen, ...names])].slice(-REMEMBERED)
    remember(SEEN_KEY, state.seen)
  },

  /**
   * These are on the page that lists the requests. One that arrives while the
   * page is open rings too: the page being open does not mean it is looked at.
   */
  listed(names) {
    ring(names)
    bookingRequests.markSeen(...names)
  },

  /** On or off for this browser. Turning it on plays it, so it is known. */
  setSound(on) {
    state.sound = on
    remember(SOUND_KEY, on)
    if (on) playChime()
  },

  async refresh() {
    const asked = property.activeName.value
    if (!asked) return

    let answer = null
    try {
      answer = await pending.fetch({ property: asked })
    } catch {
      // The next turn asks again. A count that could not be read is no reason
      // to put an error on a page that has nothing to do with requests.
      return
    }

    // The property may have been changed while the answer was on its way.
    if (answer?.property === property.activeName.value) {
      Object.assign(state, { count: answer.count, newest: answer.newest, seen: recall(SEEN_KEY, state.seen) })
      if (answer.newest) ring([answer.newest.name])
    }
  },

  /** Ask now and every half minute. Called by the shell, for users who may answer. */
  start() {
    bookingRequests.stop()
    timer = window.setInterval(bookingRequests.refresh, POLL_INTERVAL_MS)

    return bookingRequests.refresh()
  },

  stop() {
    if (timer) window.clearInterval(timer)
    timer = null
    Object.assign(state, nothing())
  },
}

/**
 * Once for a request nobody has seen or heard of, whatever the number of tabs.
 *
 * Remembered even when the sound is off or refused: it would otherwise ring for
 * an old request the moment somebody turns it on.
 */
function ring(names) {
  const known = [...state.seen, ...heardHere, ...recall(HEARD_KEY, [])]
  const news = names.filter((name) => !known.includes(name))
  if (!news.length) return

  heardHere = [...heardHere, ...news].slice(-REMEMBERED)
  remember(HEARD_KEY, [...recall(HEARD_KEY, []), ...news].slice(-REMEMBERED))
  if (state.sound) playChime()
}

function recall(key, otherwise) {
  try {
    return JSON.parse(window.localStorage.getItem(key)) ?? otherwise
  } catch {
    // Private browsing and locked-down kiosks can refuse storage.
    return otherwise
  }
}

function remember(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // The choice lasts as long as the page.
  }
}
