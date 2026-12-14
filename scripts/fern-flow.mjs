#!/usr/bin/env node
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const updater = fileURLToPath(
  new URL('../skills/fern-flow/scripts/updater.py', import.meta.url),
)
const args = ['-B', updater, ...process.argv.slice(2)]
const options = { stdio: 'inherit' }
let child = spawnSync('python3', args, options)
if (process.platform === 'win32' && child.error?.code === 'ENOENT') {
  child = spawnSync('py', ['-3', ...args], options)
}
if (child.error) {
  console.error('FernFlow 需要可运行的 Python 3.10+。请检查 PATH。')
}
process.exitCode = child.status ?? 1
