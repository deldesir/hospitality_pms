/**
 * A short, soft sound made by the browser itself: two notes, no file.
 *
 * A browser may refuse sound until somebody has clicked in the page. That is its
 * right and not an error: nothing is played, and nothing is played late either,
 * because a chime that comes with the next click announces something else.
 */

/** The two notes, a rising fourth, and how loud they get. */
const NOTES_HZ = [587, 784]
const LOUDNESS = 0.08
const NOTE_SECONDS = 0.35
const TOO_LATE_MS = 1000

let context = null

/** Play it, and say whether the browser let us. */
export async function playChime() {
  try {
    const AudioContext = window.AudioContext || window.webkitAudioContext
    if (!AudioContext) return false

    context = context || new AudioContext()

    if (context.state !== 'running') {
      const asked = Date.now()
      await context.resume()
      if (context.state !== 'running' || Date.now() - asked > TOO_LATE_MS) return false
    }

    NOTES_HZ.forEach((hertz, index) => playNote(hertz, context.currentTime + index * (NOTE_SECONDS / 2)))

    return true
  } catch {
    return false
  }
}

function playNote(hertz, at) {
  const note = context.createOscillator()
  const volume = context.createGain()

  note.type = 'sine'
  note.frequency.value = hertz
  // Rises and fades rather than starting and stopping, which would click.
  volume.gain.setValueAtTime(0, at)
  volume.gain.linearRampToValueAtTime(LOUDNESS, at + 0.03)
  volume.gain.linearRampToValueAtTime(0, at + NOTE_SECONDS)

  note.connect(volume).connect(context.destination)
  note.start(at)
  note.stop(at + NOTE_SECONDS)
}
