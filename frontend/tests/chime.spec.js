/**
 * The sound of a new request, in a browser that allows it, one that waits for a click and
 * one that has none. Whatever the browser answers, no error reaches the page.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const started = vi.fn()

function browserWithSound({ state = 'running', resume }) {
  const param = () => ({ value: 0, setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() })

  return class {
    constructor() {
      Object.assign(this, { state, currentTime: 0, destination: {} })
    }

    resume() {
      return resume ? resume.call(this) : Promise.resolve()
    }

    createOscillator() {
      return { frequency: param(), connect: (next) => next, start: started, stop: vi.fn() }
    }

    createGain() {
      return { gain: param(), connect: (next) => next }
    }
  }
}

/** The module keeps its context, so each browser gets a module of its own. */
async function chimeIn(AudioContext) {
  vi.resetModules()
  vi.stubGlobal('AudioContext', AudioContext)

  return (await import('@/utils/chime')).playChime
}

beforeEach(() => started.mockClear())
afterEach(() => vi.unstubAllGlobals())

describe('the chime', () => {
  it('plays its two notes', async () => {
    const playChime = await chimeIn(browserWithSound({}))

    expect(await playChime()).toBe(true)
    expect(started).toHaveBeenCalledTimes(2)
  })

  it('wakes a browser that has been clicked in', async () => {
    const playChime = await chimeIn(
      browserWithSound({
        state: 'suspended',
        async resume() {
          this.state = 'running'
        },
      }),
    )

    expect(await playChime()).toBe(true)
  })

  it.each([
    ['refuses', () => Promise.reject(new DOMException('not allowed', 'NotAllowedError'))],
    ['stays asleep', () => Promise.resolve()],
  ])('is silent, without an error, in a browser that %s', async (_name, resume) => {
    const playChime = await chimeIn(browserWithSound({ state: 'suspended', resume }))

    expect(await playChime()).toBe(false)
    expect(started).not.toHaveBeenCalled()
  })

  it('does not play late, with the click that finally allowed it', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValueOnce(0).mockReturnValueOnce(60_000)
    const playChime = await chimeIn(
      browserWithSound({
        state: 'suspended',
        async resume() {
          this.state = 'running'
        },
      }),
    )

    expect(await playChime()).toBe(false)
    expect(started).not.toHaveBeenCalled()
    clock.mockRestore()
  })

  it('is silent where there is no sound at all', async () => {
    const playChime = await chimeIn(undefined)

    expect(await playChime()).toBe(false)
  })
})
