import { apiResource } from '@/resources'

/** Availability search across room types for a date range. */
export function availabilitySearchResource() {
  return apiResource('availability.search', { method: 'GET' })
}

/** Whether one specific request can be sold. */
export function availabilityCheckResource() {
  return apiResource('availability.check', { method: 'GET' })
}

/** Specific rooms assignable for a whole stay. */
export function assignableRoomsResource() {
  return apiResource('availability.assignable_rooms', { method: 'GET' })
}

/** The rooms given ahead that have to change before one is free for a whole stay. */
export function roomChangesResource() {
  return apiResource('availability.room_changes', { method: 'GET' })
}
