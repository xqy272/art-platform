import { useQuery } from '@tanstack/react-query';
import { request } from './api';
import { href } from './navigation';

type Status = {hosts:{id:string;name:string;installed:boolean}[];
  bindings:{id:string;title:string;host:string;state:string|null;updated_at:string|null}[]};
const workState:Record<string,string>={ready:'候选已返回',failed:'需要处理',queued:'已提交',running:'制作中',waiting_approval:'需要批准',
  acceptance_unknown:'受理待核对',paused:'已暂停',stopped:'已停止'};

export function IntegrationStatus({online,compact=false}: {online:boolean;compact?:boolean}) {
  const status=useQuery({queryKey:['integrations'],queryFn:({signal})=>request<Status>('/integrations',{signal}),enabled:online,refetchInterval:5000});
  const info=status.data;
  const details=<>
    {info?.hosts.map(host=><p key={host.id}>{host.name} · {host.installed?'本机可找到命令':'尚未找到命令'}</p>)}
    {info?.bindings.map(binding=><a className="status-project" key={binding.id} href={href({project:binding.id,view:'home'})}>
      <strong>{binding.title}</strong><span>{info.hosts.find(host=>host.id===binding.host)?.name} · {binding.state?workState[binding.state]??binding.state:'尚无交接回执'}</span>
      {binding.updated_at&&<small>{new Date(binding.updated_at).toLocaleString()}</small>}
    </a>)}
    {info&&!info.bindings.length&&<p className="muted">当前没有绑定宿主的项目。</p>}
  </>;
  return compact ? <details className="platform-status"><summary><span className="online" />{online?'本地服务':'连接中断'}</summary><div>{details}</div></details>
    : <section className="section-block"><h2>外部 Agent 宿主</h2>{details}</section>;
}
