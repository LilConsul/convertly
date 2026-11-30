# Frontend

## Linting and formatting

Biome handles both. Config: [`biome.json`](biome.json).

- `bun run lint`: check formatting, lint rules and import order (CI runs this).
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

Nursery rules are opt-in one by one. They can change between Biome releases, so recheck them when upgrading `@biomejs/biome`.

### Exclusions

- `src/components/ui/`: shadcn-generated components are not linted or formatted, so `shadcn add` can overwrite them cleanly. Do not hand-edit them. Wrap or compose them in your own components instead.
- `src/lib/utils.ts`: `noBarrelFile` is off here, because shadcn expects the `cn` helper at this path (see `components.json`).
- `dist/` and anything in `.gitignore`.

Prefer fixing code over adding `// biome-ignore`. When an ignore really is needed, give the reason: `// biome-ignore lint/<group>/<rule>: <reason>`.
