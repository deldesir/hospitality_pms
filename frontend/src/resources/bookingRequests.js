import { apiResource } from '@/resources'
import { formatDate } from '@/utils/format'
import { t, tCount } from '@/utils/i18n'

/** Requests that wait, confirmed guests who are late, messages, numbers that must call. */
export function bookingRequestBoardResource() {
  return apiResource('booking_requests.board', { method: 'GET' })
}

/** How many wait, and the last one received. Asked by the shell on every page. */
export function pendingBookingRequestsResource() {
  return apiResource('booking_requests.pending', { method: 'GET' })
}

/**
 * The reception's answers.
 *
 * A room that has gone, a new price or an hour past come back as an ordinary
 * answer with an `error` code; only a fault or a refusal of rights throws.
 */
export function bookingRequestActions() {
  return {
    confirm: apiResource('booking_requests.confirm'),
    decline: apiResource('booking_requests.decline'),
    release: apiResource('booking_requests.release'),
    setCallOnly: apiResource('booking_requests.set_call_only'),
    closeMessage: apiResource('booking_requests.close_message'),
  }
}

/** `2026-08-08T17:30:00+03:00` -> `17:30`: the hotel's hour, whatever zone the screen is in. */
export function hotelHour(moment) {
  return String(moment || '').slice(11, 16)
}

/** The day of the same moment, for one that may not be today. */
export function hotelDay(moment) {
  return formatDate(String(moment || '').slice(0, 10), { year: undefined })
}

/** When the guest wants to come: a day with its hours, or a day with its nights. */
export function stayLabel(row) {
  const day = formatDate(row.day, { weekday: 'short', year: undefined })

  if (row.kind === 'moment') {
    const key = row.ends_next_day ? 'page.booking_requests.hours_next_day' : 'page.booking_requests.hours'

    return t(key, { day, start: row.start, end: row.end })
  }

  return tCount('page.booking_requests.nights', row.nights, { day })
}

/** Minutes while they matter, and beyond an hour the hour the answer is due by. */
export function timeLeftLabel(row) {
  if (row.minutes_left > 60) {
    return t('page.booking_requests.answer_before', { time: hotelHour(row.answer_due_by) })
  }
  if (row.minutes_left < 1) return t('page.booking_requests.under_a_minute')

  return tCount('page.booking_requests.minutes_left', row.minutes_left)
}
