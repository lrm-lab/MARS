import type {Translate} from './api'

export function DeviceHistory({t}:{t:Translate}) {
  return <p className="meta">{t(
    '断开后，此连接无法再读取内容。已读内容可能保留在客户端的会话历史中。处理敏感内容时，建议新开会话。',
    'Disconnecting blocks further reads through this connection. Previously read content may remain in the client’s chat history. Start a new chat for sensitive work.'
  )}</p>
}
