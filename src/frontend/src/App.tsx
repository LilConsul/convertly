import { ArrowUpRight } from 'lucide-react'
import { ApiStatus } from '@/components/ApiStatus'
import { ConverterWorkspace } from '@/components/ConverterWorkspace'
import { FormatList } from '@/components/FormatList'
import { LimitsInfo } from '@/components/LimitsInfo'
import { Logo, LogoMark } from '@/components/Logo'
import { buttonVariants } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Separator } from '@/components/ui/separator'

const REPO_URL = 'https://github.com/LilConsul/convertly'

const STEPS = [
  { title: 'Upload a file', text: 'Choose the file you want to convert.' },
  { title: 'Pick a format', text: 'Select what it should become.' },
  { title: 'Download it', text: 'Save the result. Both files expire after a while.' },
] as const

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

        <main className="flex flex-1 flex-col gap-16 pt-12 pb-24 sm:gap-24 sm:pt-20">
          <section className="grid items-center gap-12 lg:grid-cols-[1fr_auto]">
            <div className="flex flex-col gap-6">
              <p className="text-muted-foreground flex items-center gap-3 text-xs tracking-[0.25em] uppercase">
                <span aria-hidden="true" className="bg-brand h-px w-8" />
                File conversion
              </p>
              <h1 className="max-w-3xl font-serif text-5xl leading-[1.05] tracking-tight sm:text-7xl">
                Convert files, <em className="text-muted-foreground">without the clutter.</em>
              </h1>
              <p className="text-muted-foreground max-w-xl text-lg">
                Upload a file, pick a target format, download the result. Uploads and results are
                deleted automatically, so nothing stays around longer than it needs to.
              </p>
            </div>
            <div className="group/logo hidden lg:block">
              <LogoMark className="size-64" />
            </div>
          </section>

          <ol className="grid gap-8 sm:grid-cols-3">
            {STEPS.map(({ title, text }, index) => (
              <li key={title} className="border-border flex flex-col gap-2 border-t pt-4">
                <span className="text-brand font-serif text-lg italic">0{index + 1}</span>
                <h2 className="text-lg font-medium">{title}</h2>
                <p className="text-muted-foreground text-sm">{text}</p>
              </li>
            ))}
          </ol>

          <section className="grid gap-10 lg:grid-cols-[1fr_2fr] lg:gap-16">
            <div className="flex flex-col gap-8">
              <div className="flex flex-col gap-3">
                <h2 className="font-serif text-3xl tracking-tight">What it handles</h2>
                <p className="text-muted-foreground">
                  Every conversion the service supports right now, straight from the API.
                </p>
              </div>
              <Separator />
              <LimitsInfo />
            </div>
            <Card className="shadow-sm">
              <CardHeader>
                <CardTitle>Supported conversions</CardTitle>
                <CardDescription>Source format on the left, targets on the right.</CardDescription>
              </CardHeader>
              <CardContent>
                <FormatList />
              </CardContent>
            </Card>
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
