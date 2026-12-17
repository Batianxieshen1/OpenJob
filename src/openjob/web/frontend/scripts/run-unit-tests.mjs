import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const rootDir = path.resolve(__dirname, '..')
const testsDir = path.join(rootDir, 'tests')
const srcDir = path.join(rootDir, 'src')

const testFiles = fs
  .readdirSync(testsDir)
  .filter(name => name.endsWith('.test.ts') || name.endsWith('.test.tsx'))
  .sort()
  .map(name => path.join(testsDir, name))

if (testFiles.length === 0) {
  console.error('No frontend unit test files found in tests/.')
  process.exit(1)
}

const outDir = fs.mkdtempSync(path.join(os.tmpdir(), 'openjob-fe-tests-'))

try {
  await build({
    entryPoints: testFiles,
    outdir: outDir,
    bundle: true,
    format: 'esm',
    platform: 'node',
    target: 'node20',
    outExtension: { '.js': '.mjs' },
    external: ['node:*'],
    plugins: [
      {
        name: 'alias-at-src',
        setup(pluginBuild) {
          pluginBuild.onResolve({ filter: /^@\// }, args => {
            const rel = args.path.slice(2)
            for (const ext of ['', '.ts', '.tsx', '.js', '.jsx', '/index.ts', '/index.tsx']) {
              const candidate = path.join(srcDir, rel + ext)
              if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
                return { path: candidate }
              }
            }
            return null
          })
        },
      },
    ],
  })

  const builtFiles = fs
    .readdirSync(outDir)
    .filter(name => name.endsWith('.mjs'))
    .sort()
    .map(name => path.join(outDir, name))

  const result = spawnSync(process.execPath, ['--test', ...builtFiles], {
    stdio: 'inherit',
    cwd: rootDir,
  })
  process.exitCode = result.status ?? 1
} finally {
  fs.rmSync(outDir, { recursive: true, force: true })
}
