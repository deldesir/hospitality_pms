<!--
  The rooms given ahead that have to change before one is free for a whole stay.

  Give it `changes` when the availability search already named them, or `ask`, the
  stay a room list came back empty for, and it asks the server itself. It only tells:
  the desk makes each change on the reservation it names, in the order shown.
-->
<template>
  <p v-if="ask && answer.data?.free_from" class="text-p-sm text-ink-gray-6">
    {{ t('page.room_changes.free_from', { time: answer.data.free_from }) }}
  </p>
  <div v-if="told.length" class="space-y-2 rounded border border-outline-amber-1 bg-surface-amber-1 p-3">
    <p class="text-p-sm text-ink-amber-3">
      {{ told.length === 1 ? t('page.room_changes.one') : t('page.room_changes.several') }}
    </p>
    <ol class="space-y-1">
      <li v-for="change in told" :key="change.room_line" class="text-p-sm text-ink-gray-8">
        {{
          t('page.room_changes.change', {
            guest: change.guest_name || change.reservation,
            arrival: formatDate(change.arrival_date),
            departure: formatDate(change.departure_date),
            from: change.from_number,
            to: change.to_number,
          })
        }}
        <RouterLink
          class="underline"
          :to="{ name: 'Reservation', params: { id: change.reservation } }"
          @click="$emit('leave')"
        >
          {{ t('page.room_changes.open') }}
        </RouterLink>
      </li>
    </ol>
  </div>
  <p v-else-if="ask && answer.data?.fits === false" class="text-p-sm text-ink-gray-6">
    {{ t('page.room_changes.none') }}
  </p>
</template>

<script setup>
import { computed, watch } from 'vue'
import { RouterLink } from 'vue-router'

import { roomChangesResource } from '@/resources/availability'
import { formatDate } from '@/utils/format'
import { t } from '@/utils/i18n'

const props = defineProps({
  changes: { type: Array, default: () => [] },
  ask: { type: Object, default: null },
})

defineEmits(['leave'])

const answer = roomChangesResource()

const told = computed(() => (props.ask ? answer.data?.changes || [] : props.changes))

// The answer is a help beside an empty list, so a refusal to give it shows nothing.
watch(
  () => JSON.stringify(props.ask),
  () => {
    answer.reset?.()
    if (props.ask) answer.fetch(props.ask)?.catch?.(() => {})
  },
  { immediate: true },
)
</script>
