// Node 22. Run the frontend's exported functions without a browser or network.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'

const [modulePath, contractPath, manifestPath, recoveryPath] = process.argv.slice(2)
const { cut, validateProject, acceptArtifact, newer, identify } = await import(pathToFileURL(modulePath))
const contract = JSON.parse(readFileSync(contractPath))
const { sources } = JSON.parse(readFileSync(manifestPath))
const { project, editedProject, edit, events } = contract
assert.deepEqual(cut(project), edit)
validateProject(editedProject)
assert.throws(() => cut(editedProject))
assert.throws(() => validateProject({ ...project, revision: 'r2' }))
assert.equal(acceptArtifact('r2', 'r1', 'r1'), false)
assert.equal(acceptArtifact('r2', 'r2', 'r1'), false)
assert.equal(acceptArtifact('r2', 'r2', 'r2'), true)
let view = contract.view
const accepted = []
for (const [index, incoming] of events.entries()) {
  if (newer(view, incoming)) {
    view = incoming
    accepted.push(index)
  }
}
assert.deepEqual(accepted, [2])
assert.equal(view.revision, 'r2')
assert.equal(view.seq, 3)
if (recoveryPath) {
  const recovery = JSON.parse(readFileSync(recoveryPath))
  const acceptedPolls = []
  let cursor = { revision: 'r2', jobId: recovery.committed.jobs[0], seq: 1 }
  for (const [index, event] of recovery.poll.entries()) {
    if (newer(cursor, event)) {
      acceptedPolls.push(index)
      cursor = event
    }
  }
  assert.deepEqual(acceptedPolls, [0, 5])
  assert.deepEqual(acceptedPolls, recovery.accepted)
  assert.equal(cursor.artifactId, recovery.download.artifactId)
  assert.equal(cursor.revision, recovery.download['X-Revision'])
  assert.equal('"' + cursor.sha256 + '"', recovery.download.ETag)
  console.log(JSON.stringify({ scope: 'simulated-poll', acceptedPolls }))
}
for (const key of 'abcdefghij') {
  const data = readFileSync(new URL(key + '.mov', pathToFileURL(manifestPath)))
  assert.equal(await identify(new File([data], 'same-name.mov'), sources), key)
  data[0] ^= 1
  await assert.rejects(identify(new File([data], key + '.mov'), sources))
}
console.log(JSON.stringify({ scope: 'frontend-functions', sources: 10, accepted, view, edit }))
