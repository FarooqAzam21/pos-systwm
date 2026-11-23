import { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { MessageSquare, Plus, Send, Sparkles, Trash2 } from 'lucide-react'
import { aiManagerService } from '../services/aiManagerService'
import { getApiErrorMessage } from '../services/api'

export default function AIManager() {
  const [configured, setConfigured] = useState(null)
  const [threads, setThreads] = useState([])
  const [conversationId, setConversationId] = useState(null)
  const [messages, setMessages] = useState([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function refreshThreads() { setThreads(await aiManagerService.list()) }
  useEffect(() => {
    aiManagerService.status().then((value) => setConfigured(value.configured)).catch((e) => setError(getApiErrorMessage(e)))
    refreshThreads().catch((e) => setError(getApiErrorMessage(e)))
  }, [])
  async function openThread(id) {
    try { const thread = await aiManagerService.get(id); setConversationId(id); setMessages(thread.messages || []); setError('') }
    catch (e) { setError(getApiErrorMessage(e)) }
  }
  async function send(event) {
    event.preventDefault()
    const message = draft.trim()
    if (!message || busy) return
    setBusy(true); setError(''); setDraft('')
    setMessages((items) => [...items, { role: 'user', content: message }])
    try {
      const result = await aiManagerService.ask(message, conversationId)
      setConversationId(result.conversation_id)
      setMessages((items) => [...items, { role: 'assistant', content: result.answer, data: { data: result.data, chart: result.chart } }])
      await refreshThreads()
    } catch (e) { setError(getApiErrorMessage(e)); setMessages((items) => items.filter((item) => !(item.role === 'user' && item.content === message))) }
    finally { setBusy(false) }
  }
  async function removeThread(id) {
    try { await aiManagerService.remove(id); if (id === conversationId) { setConversationId(null); setMessages([]) }; await refreshThreads() }
    catch (e) { setError(getApiErrorMessage(e)) }
  }
  return <div className="page-stack ai-manager-page">
    <header className="page-header"><div><span className="eyebrow"><Sparkles size={15} /> ORVION INTELLIGENCE</span><h1>AI Manager</h1><p>Ask questions about the actual sales, expenses, products, and stock in your workspace.</p></div></header>
    {configured === false && <div className="notice-card"><strong>AI explanations are not configured</strong><p>Verified analytics remain available. Add AI_PROVIDER, AI_API_KEY, and AI_MODEL to enable conversational explanations.</p></div>}
    {error && <div className="notice-card" role="alert">{error}</div>}
    <div className="ai-workspace">
      <aside className="panel ai-history"><div className="panel-heading"><div><h2>Conversations</h2><p>Private to your account</p></div><button className="icon-button" aria-label="New conversation" onClick={() => { setConversationId(null); setMessages([]) }}><Plus size={18} /></button></div>
        {threads.map((thread) => <div className={`ai-thread ${thread.id === conversationId ? 'active' : ''}`} key={thread.id}><button onClick={() => openThread(thread.id)}><MessageSquare size={15} /><span>{thread.title}</span></button><button className="icon-button" aria-label={`Delete ${thread.title}`} onClick={() => removeThread(thread.id)}><Trash2 size={14} /></button></div>)}</aside>
      <section className="panel ai-chat"><div className="ai-messages">
        {messages.length === 0 && <div className="ai-welcome"><span><Sparkles /></span><h2>What would you like to understand?</h2><p>Try “How much did I sell this month?”, “Which products sold the most?”, or “Show my low stock”.</p></div>}
        {messages.map((message, index) => <article className={`ai-message ${message.role}`} key={`${index}-${message.content.slice(0, 20)}`}><div className="ai-bubble"><p>{message.content}</p>
          {message.data?.chart?.data?.length > 0 && <div className="ai-chart"><h3>{message.data.chart.title}</h3><ResponsiveContainer width="100%" height={250}><BarChart data={message.data.chart.data}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="label" /><YAxis /><Tooltip /><Bar dataKey="value" fill="#6d5ce8" radius={[5, 5, 0, 0]} /></BarChart></ResponsiveContainer></div>}
          {message.data?.data && <details className="ai-data"><summary>View verified figures</summary><pre>{JSON.stringify(message.data.data, null, 2)}</pre></details>}
        </div></article>)}
        {busy && <div className="ai-typing">Checking workspace data…</div>}
      </div><form className="ai-composer" onSubmit={send}><textarea value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={2000} rows={2} placeholder="Ask about your business…" aria-label="Message AI Manager" onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); e.currentTarget.form.requestSubmit() } }} /><button className="primary-button" disabled={busy || !draft.trim()} aria-label="Send message"><Send size={17} /></button></form></section>
    </div>
  </div>
}
