import { useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowLeft, ArrowRight, UsersRound } from 'lucide-react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { discussions } from '../data/gateway'
import { useDiscussion } from '../data/use-discussion'
import { Avatar, BackLink, ScreenState } from '../ui/studio-ui'
import type { Guest } from '../data/contract'
import { RoundtableArt } from '../ui/portraits'

interface SetupInput {
  topic: string
  expert_count: number
}

function SetupHeading({ confirm = false }: { confirm?: boolean }) {
  return (
    <>
      <BackLink />
      <div className="setup-heading">
        <h1>{confirm ? '确认嘉宾阵容' : '发起讨论'}</h1>
        <ol className="setup-steps" aria-label="讨论设置进度">
          <li aria-current={confirm ? undefined : 'step'}><span>1</span>设置议题</li>
          <li aria-current={confirm ? 'step' : undefined}><span>2</span>确认阵容</li>
        </ol>
      </div>
    </>
  )
}

export function CreatePage() {
  const location = useLocation()
  const navigate = useNavigate()
  const initial = location.state as SetupInput | null
  const [topic, setTopic] = useState(initial?.topic ?? '')
  const [count, setCount] = useState(initial?.expert_count ?? 4)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const length = Array.from(topic.trim()).length
  const tooLong = length > 200

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || tooLong || length === 0) return
    setPending(true)
    setError('')
    try {
      const draft = await discussions.create({ topic: topic.trim(), expert_count: count })
      navigate('/discussions/' + draft.id + '/confirm')
    } catch (error) {
      setError(error instanceof Error ? error.message : '未能生成嘉宾阵容，请重试。')
      setPending(false)
    }
  }

  return (
    <main className="studio-container subpage">
      <SetupHeading />
      <div className="setup-split">
        <form className="topic-form" onSubmit={submit}>
          <div>
            <label className="field-label" htmlFor="topic">讨论议题</label>
            <textarea id="topic" rows={4} value={topic} onChange={event => setTopic(event.target.value)}
              placeholder="例如，学校应该如何允许学生使用 AI？"
              aria-describedby="topic-length" aria-invalid={tooLong} required />
            <div className="field-foot"><span>输入希望嘉宾讨论的问题。</span><span id="topic-length" className={tooLong ? 'invalid-text' : ''}>{length} / 200</span></div>
          </div>
          <fieldset>
            <legend className="field-label">专家人数</legend>
            <div className="expert-options">
              {[2, 3, 4, 5, 6].map(number => (
                <label key={number}>
                  <input type="radio" name="expert_count" value={number} checked={count === number} onChange={() => setCount(number)} />
                  <span>{number}</span>
                </label>
              ))}
            </div>
            <p className="field-hint">另有 1 位主持人负责开场、串联和总结。</p>
          </fieldset>
          {error && <p className="form-error" role="alert">{error}</p>}
          <div className="form-actions">
            <button className="button primary" type="submit" disabled={pending || !length || tooLong}>
              {pending ? <><span className="spinner" aria-hidden />正在生成…</> : <>生成嘉宾阵容<ArrowRight size={18} aria-hidden /></>}
            </button>
          </div>
        </form>
        <div className="setup-image" aria-hidden><RoundtableArt /></div>
      </div>
    </main>
  )
}

function ExpertPreview({ guest }: { guest: Guest }) {
  return (
    <article className="expert-preview">
      <div className="person-row"><Avatar guest={guest} /><div><h3>{guest.name}</h3><p>{guest.title}</p></div></div>
      <div className="stance"><span>立场</span><p>{guest.stance}</p></div>
    </article>
  )
}

export function LineupPage({ id }: { id: string }) {
  const { view, retry } = useDiscussion(id, false)
  const navigate = useNavigate()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  if (view.phase !== 'ready') return <main className="studio-container subpage"><SetupHeading confirm />
    {view.phase === 'loading' ? <ScreenState message="正在读取阵容…" pending /> : <ScreenState message={view.message} onRetry={retry} />}
  </main>
  const { room } = view
  if (room.status !== 'draft') return <Navigate replace to={'/discussions/' + id} />
  const host = room.guests.find(guest => guest.role === 'host')
  const experts = room.guests.filter(guest => guest.role === 'expert')
  const input = { topic: room.topic, expert_count: room.expert_count }

  async function start() {
    if (pending) return
    setPending(true)
    setError('')
    try {
      await discussions.start(id)
      navigate('/discussions/' + id, { replace: true })
    } catch (error) {
      setError(error instanceof Error ? error.message : '未能开始讨论，请重试。')
      setPending(false)
    }
  }

  return (
    <main className="studio-container subpage">
      <SetupHeading confirm />
      <div className="host-card">
        {host && <div className="person-row">
          <Avatar guest={host} size="large" />
          <div><span className="host-label">主持人</span><h2>{host.name}</h2><p>{host.title}</p><p className="host-stance">{host.stance}</p></div>
        </div>}
        <div className="topic-preview"><span className="field-hint">议题</span><p>{room.topic}</p></div>
      </div>
      <section className="lineup" aria-labelledby="lineup-title">
        <div className="section-title"><h2 id="lineup-title">参会专家</h2><span className="list-count"><UsersRound size={15} aria-hidden />{experts.length} 位</span></div>
        <div className="lineup-grid">{experts.map(guest => <ExpertPreview key={guest.id} guest={guest} />)}</div>
      </section>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="confirm-actions">
        <Link className="button secondary" to="/discussions/new" state={input}><ArrowLeft size={17} aria-hidden />返回调整</Link>
        <button className="button primary" onClick={start} disabled={pending}>
          {pending ? '正在开始…' : <>确认并进入演播厅<ArrowRight size={18} aria-hidden /></>}
        </button>
      </div>
    </main>
  )
}
