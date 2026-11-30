# Frontend

## Linting and formatting

Biome handles both. Config: [`biome.json`](biome.json).

- `bun run lint`: check formatting, lint rules and import order.
- `bun run format`: apply safe fixes and formatting.

### Formatting

2-space indent, 100-char lines, single quotes, no semicolons. Imports are sorted automatically.

### Rules

All rules are errors. The base is Biome's `recommended` preset, plus these:

| Group       | Rules                                                                                                                          | Why                                                                                          |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------- |
| correctness | `noUnusedImports`, `noUnusedVariables`, `noUnusedFunctionParameters`                                                           | No dead code. Prefix with `_` for intentionally unused params.                               |
| correctness | `noUndeclaredDependencies`                                                                                                     | Import only packages listed in `package.json`.                                               |
| correctness | `useExhaustiveDependencies`, `useHookAtTopLevel`, `noNestedComponentDefinitions`                                               | Rules of React hooks/components.                                                             |
| correctness | `useUniqueElementIds`                                                                                                          | Use `useId()` rather than hard-coded `id`s.                                                  |
| suspicious  | `noConsole` (allows `console.warn` / `console.error`), `noExplicitAny`, `noTsIgnore`, `noEmptyBlockStatements`, `noShadow`     | Common bug sources.                                                                          |
| suspicious  | `noLeakedRender`                                                                                                               | `{count && <X />}` renders `0`; use a boolean condition.                                     |
| style       | `useImportType`, `useExportType`, `useNodejsImportProtocol`                                                                    | Type-only imports and `node:` prefixes.                                                      |
| style       | `noNonNullAssertion`, `useConst`, `noParameterAssign`, `noInferrableTypes`, `useAsConstAssertion`, `useTemplate`, `useAtIndex` | Safer, more explicit TypeScript.                                                             |
| style       | `useBlockStatements`, `noUselessElse`, `useCollapsedIf`, `useSelfClosingElements`                                              | Consistent control flow and JSX.                                                             |
| style       | `noEnum`                                                                                                                       | Use union types or `as const` objects.                                                       |
| style       | `useReactFunctionComponents`                                                                                                   | No class components.                                                                         |
| style       | `useFilenamingConvention`                                                                                                      | Files are `camelCase`, `kebab-case` or `PascalCase` (components).                            |
| complexity  | `noForEach`, `noExcessiveCognitiveComplexity`, `noUselessFragments`                                                            | Use `for…of`; keep functions small.                                                          |
| a11y        | whole group                                                                                                                    | Every accessibility rule, not only the recommended ones.                                     |
| performance | `noBarrelFile`, `noReExportAll`, `noNamespaceImport`                                                                           | Import from the defining module; no `import * as`.                                           |
| nursery     | `noFloatingPromises`, `noMisusedPromises`                                                                                      | Await promises or handle them with `.catch()`. Use `void` only when ignoring one on purpose. |
| nursery     | `useExhaustiveSwitchCases`                                                                                                     | `switch` over a union must handle every member.                                              |
| nursery     | `useTailwindSortedClasses`                                                                                                     | Canonical Tailwind class order. Its fix is marked safe, so `bun run format` sorts classes.   |

`complexity/useLiteralKeys` is turned off. It conflicts with TypeScript's `noPropertyAccessFromIndexSignature` (see below), which requires `process.env['API_URL']` rather than `process.env.API_URL`.

Nursery rules are opt-in one by one. They can change between Biome releases, so recheck them when upgrading `@biomejs/biome`.

### Exclusions

- `src/components/ui/`: shadcn-generated components are not linted or formatted, so `shadcn add` can overwrite them cleanly. Do not hand-edit them. Wrap or compose them in your own components instead.
- `src/lib/utils.ts`: `noBarrelFile` is off here, because shadcn expects the `cn` helper at this path (see `components.json`).
- `dist/` and anything in `.gitignore`.

Prefer fixing code over adding `// biome-ignore`. When an ignore really is needed, give the reason: `// biome-ignore lint/<group>/<rule>: <reason>`.

## Type checking

`bun run typecheck` runs `tsc -b --noEmit` over both projects: `tsconfig.app.json` for `src/` and `tsconfig.node.json` for `vite.config.ts`. It is a separate step from `bun run build`, so you can check types without bundling.

Both configs use `strict` plus these:

| Option                                                                                                                         | Effect                                                                                                   |
| ------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `noUncheckedIndexedAccess`                                                                                                     | `arr[i]` and `record[key]` are typed `T \| undefined`, so check before use.                              |
| `exactOptionalPropertyTypes`                                                                                                   | `{ a?: string }` cannot be set to `undefined` explicitly. Omit the key or type it `string \| undefined`. |
| `noPropertyAccessFromIndexSignature`                                                                                           | Index-signature keys need bracket access (`env['X']`), so dynamic keys stand out.                        |
| `noImplicitReturns`                                                                                                            | Every code path of a function that returns a value must return one.                                      |
| `noImplicitOverride`                                                                                                           | Overriding class members need `override`.                                                                |
| `noUncheckedSideEffectImports`                                                                                                 | Side-effect imports (`import './index.css'`) must resolve.                                               |
| `noUnusedLocals`, `noUnusedParameters`, `noFallthroughCasesInSwitch`, `erasableSyntaxOnly`, `forceConsistentCasingInFileNames` | Dead code, `switch` fallthrough, non-erasable TS syntax (enums, namespaces) and file-name casing.        |

Do not silence errors with `as` casts, `!` or `@ts-ignore`; Biome bans `@ts-ignore` and `!` anyway. Use `@ts-expect-error` with a comment only as a last resort.

## Testing

Vitest with Testing Library, running in `jsdom`. Config: the `test` block in [`vite.config.ts`](vite.config.ts), so tests share the app's plugins and the `@/` alias.

- `bun run test`: run all tests once.
- `bun run test:watch`: rerun tests as files change.
- `bun run test:coverage`: run with v8 coverage. The report is written to `coverage/`, which is gitignored.

### Conventions

- Tests sit next to the code they test, as `*.test.ts` / `*.test.tsx`. For example, `src/App.tsx` is tested by `src/App.test.tsx`.
- Shared setup lives in [`src/test/setup.ts`](src/test/setup.ts). It registers the jest-dom matchers (`toBeInTheDocument`, …) and unmounts components after each test.
- Vitest globals are off. Import `describe`, `it`, `expect` and `vi` from `vitest`.
- Query the way a user would: `getByRole` or `getByText` before `getByTestId`. Use `findBy…` for anything that appears after an async update.
- Drive interactions with `userEvent.setup()`, not `fireEvent`.
- Never call the real network. Stub `fetch` with `vi.stubGlobal('fetch', vi.fn<typeof fetch>())`. Mocks and stubbed globals are restored after each test (`restoreMocks`, `unstubGlobals`).
- Coverage skips `src/main.tsx`, the test files and `src/components/ui/` (shadcn-generated code).
