import { ArrowUpRight } from 'lucide-react'
import { ApiStatus } from '@/components/ApiStatus'
import { ConverterWorkspace } from '@/components/ConverterWorkspace'
import { Logo, LogoMark } from '@/components/Logo'
import { buttonVariants } from '@/components/ui/button'

const REPO_URL = 'https://github.com/LilConsul/convertly'

export default function App() {
  return (
    <>
      {/* Paper grain over the page background; cards sit above it. */}
      <div
        aria-hidden="true"
        className="bg-grain pointer-events-none fixed inset-0 -z-10 opacity-20"
      />

      <div className="mx-auto flex min-h-svh max-w-5xl flex-col px-6">
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-6">
          <Logo />
          <div className="flex items-center gap-1">
            <ApiStatus />
            <a
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
              className={buttonVariants({ variant: 'ghost', size: 'sm' })}
            >
              GitHub
              <ArrowUpRight data-icon="inline-end" />
            </a>
          </div>
        </header>

        <main className="flex flex-1 flex-col gap-10 pt-8 pb-16 sm:pt-12">
          <section className="flex flex-col gap-4">
            <h1 className="max-w-3xl font-serif text-4xl leading-[1.05] tracking-tight sm:text-5xl">
              Convert files, <em className="text-muted-foreground">without the clutter.</em>
            </h1>
            <p className="text-muted-foreground max-w-xl text-lg">
              Upload a file, pick a target format, download the result. Uploads and results are
              deleted automatically, so nothing stays around longer than it needs to.
            </p>
          </section>

          <ConverterWorkspace />
        </main>

        <footer className="border-border text-muted-foreground flex flex-col justify-between gap-3 border-t py-6 text-sm sm:flex-row sm:items-center">
          <span className="flex items-center gap-2">
            <LogoMark className="size-4" />
            convertly — also available as an HTTP API and a CLI.
          </span>
          <nav aria-label="Project links" className="flex gap-5">
            <a
              className="hover:text-foreground underline-offset-4 hover:underline"
              href="/api/docs"
            >
              API docs
            </a>
            <a
              className="hover:text-foreground underline-offset-4 hover:underline"
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
            >
              Source on GitHub
            </a>
          </nav>
        </footer>
      </div>
    </>
  )
}
