<!--
  The sound of a new booking request, on or off for this browser.

  Turning it on plays it once: that is how somebody knows what to listen for, and
  the click is also what the browser waits for before it allows any sound.
-->
<template>
  <Button
    variant="ghost"
    :icon="bookingRequests.state.sound ? 'volume-2' : 'volume-x'"
    :label="bookingRequests.state.sound ? t('page.booking_requests.sound_off') : t('page.booking_requests.sound_on')"
    @click="bookingRequests.setSound(!bookingRequests.state.sound)"
  />
</template>

<script setup>
import { Button } from 'frappe-ui'

import { bookingRequests } from '@/stores/bookingRequests'
import { t } from '@/utils/i18n'
</script>
