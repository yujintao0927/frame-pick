// Run with node docs/frontend/check.mjs. Synthetic contract examples only.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const example = JSON.parse(read('../07-backend.md').split('```json')[1].split('```')[0])
const command = JSON.parse(read('../07-backend.md').split('```json')[2].split('```')[0]).commands[0]
function locate(clips, anchor) {
  const clip = clips.find(c => c.id === anchor.clipId &&
    c.inUs <= anchor.sourceUs && anchor.sourceUs < c.outUs)
  return clip ? clip.startUs + anchor.sourceUs - clip.inUs : null
}
function duration(clips) {
  return clips.reduce((sum, c) => sum + c.outUs - c.inUs, 0)
}
const before = example.clips
const after = structuredClone(before)
const [a, b] = after
assert.equal(command.clipId, a.id)
assert.equal(command.fromSourceUs, a.inUs)
a.inUs = command.toSourceUs
b.startUs = a.outUs - a.inUs
const anchor = example.overlays[0].anchor
assert.deepEqual([duration(before), locate(before, anchor)], [9000000, 6000000])
assert.deepEqual([duration(after), locate(after, anchor)], [8000000, 5000000])
assert.equal(locate(after, {clipId:a.id, sourceUs:a.outUs}), null)
assert.equal(locate(after, {clipId:b.id, sourceUs:b.inUs}), 4000000)
assert.equal(locate(after, {clipId:a.id, sourceUs:command.fromSourceUs}), null)

console.log('PASS: r1/r2 timing and boundaries')
