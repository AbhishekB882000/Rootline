import { useState } from 'react'
import { MessageCircleQuestion } from 'lucide-react'
import type { PlanQuestion, TestPlan } from '@/types'
import { Panel } from '@/components/ui/Panel'
import { Button } from '@/components/ui/Button'
import { TextArea } from '@/components/ui/form'
import { useValidationMutations } from './hooks'

function QuestionRow({ question, plan, editable }: { question: PlanQuestion; plan: TestPlan; editable: boolean }) {
  const { answerQuestion } = useValidationMutations()
  const [draft, setDraft] = useState<string | null>(null)
  const save = () => {
    if (draft === null) return
    answerQuestion.mutate({ planId: plan.id, questionId: question.id, answer: draft }, { onSuccess: () => setDraft(null) })
  }
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <p className="text-xs text-fg">
        <span className="mr-1 font-mono text-2xs font-semibold text-accent-strong">{question.number}.</span>
        {question.question}
      </p>
      <p className="text-2xs text-fg-subtle">{question.related}</p>
      {draft !== null ? (
        <div className="mt-1 space-y-1">
          <TextArea autoFocus rows={2} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label={`Answer to question ${question.number}`} />
          <div className="flex justify-end gap-2">
            <Button size="sm" onClick={() => setDraft(null)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" disabled={answerQuestion.isPending} onClick={save}>
              Save
            </Button>
          </div>
          {answerQuestion.isError && <p className="text-2xs text-danger-ink">{answerQuestion.error.message}</p>}
        </div>
      ) : (
        <div className="mt-0.5 flex items-start justify-between gap-2">
          {question.answer ? <p className="min-w-0 whitespace-pre-line text-xs font-medium text-success-ink">{question.answer}</p> : <span />}
          {editable && (
            <button type="button" onClick={() => setDraft(question.answer ?? '')} className="shrink-0 text-2xs font-medium text-accent-strong hover:underline">
              {question.answer ? 'Edit' : 'Answer'}
            </button>
          )}
        </div>
      )}
    </li>
  )
}

/** Open questions on a plan, unanswered first. They travel with the plan through Excel. */
export function PlanQuestions({ plan, editable }: { plan: TestPlan; editable: boolean }) {
  const questions = plan.questions ?? []
  if (!questions.length) return null
  const open = questions.filter((q) => !q.answer).length
  const ordered = [...questions].sort((a, b) => Number(Boolean(a.answer)) - Number(Boolean(b.answer)) || a.number - b.number)
  return (
    <Panel title={open ? `Open Questions (${open} open)` : 'Open Questions'} info="Items to confirm before the limits in this plan can be trusted" bodyClassName="max-h-96 overflow-y-auto">
      {open === 0 && (
        <p className="mb-2 flex items-center gap-1.5 text-xs text-success-ink">
          <MessageCircleQuestion className="size-3.5" aria-hidden />
          All answered.
        </p>
      )}
      <ul className="divide-y divide-border">
        {ordered.map((q) => (
          <QuestionRow key={q.id} question={q} plan={plan} editable={editable} />
        ))}
      </ul>
    </Panel>
  )
}
