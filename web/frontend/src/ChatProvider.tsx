import type { ReactNode } from "react"
import { ChatContext, useChatSession } from "./chat-session"

export function ChatProvider({
  enabled,
  edit,
  children,
}: {
  enabled: boolean
  edit: (value: string) => void
  children: ReactNode
}) {
  const session = useChatSession(enabled, edit)
  return <ChatContext.Provider value={session}>{children}</ChatContext.Provider>
}
