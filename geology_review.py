"""Vector PDF label review: prepare a project, then open the local workbench."""
import argparse
from pathlib import Path

def main():
    root=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare',help='检测一个 PDF，建立新的核对工程')
    p.add_argument('pdf');p.add_argument('--out',required=True);p.add_argument('--page',type=int,default=1)
    group=p.add_mutually_exclusive_group();group.add_argument('--clip',nargs=4,type=float);group.add_argument('--full-page',action='store_true')
    p.add_argument('--no-ocr',action='store_true');p.add_argument('--min-height',type=int,default=17);p.add_argument('--max-height',type=int,default=132);p.add_argument('--shape-threshold',type=float,default=.48)
    p.add_argument('--adaptive',action='store_true',help='字体文字与轮廓双通路，按本图估计字高')
    s=sub.add_parser('serve',help='打开本地核对工具');s.add_argument('--root',default=str(root/'outputs/vector_review_projects'));s.add_argument('--project',default='1');s.add_argument('--port',type=int,default=8765)
    l=sub.add_parser('launch',help='一键启动并在浏览器打开核对工具');l.add_argument('--root',default=str(root/'outputs/vector_review_projects'));l.add_argument('--project',default='1');l.add_argument('--port',type=int,default=8765)
    l.add_argument('--view',choices=['labels','links','studio'],default='labels',help='打开字符串核对、背景区域或多图工作台')
    l.add_argument('--background',action='store_true',help='在后台运行，关闭启动窗口不停止服务')
    a=sub.add_parser('associate',help='将已核对字符串关联到可见色块与引导线');a.add_argument('--root',default=str(root/'outputs/vector_review_projects'));a.add_argument('--project',default='1');a.add_argument('--reviewed',action='store_true',help='使用用户声明已核对的当前保留框')
    args=parser.parse_args()
    if args.command=='associate':
        from review_app.association import run_association
        if Path(args.project).name!=args.project or args.project in ('.','..'):parser.error('工程名称无效')
        run_association(Path(args.root)/args.project,args.reviewed)
    elif args.command=='prepare':
        import pymupdf as fitz
        from review_app.prepare import prepare
        clip=args.clip
        if args.full_page:
            with fitz.open(args.pdf) as doc:
                if not 1<=args.page<=len(doc):parser.error('页码超出范围')
                page=doc[args.page-1];page.set_rotation(0);clip=list(page.rect)
        prepare(args.pdf,args.out,args.page,clip,not args.no_ocr,args.min_height,args.max_height,args.shape_threshold,args.adaptive)
    else:
        from review_app.server import serve
        if args.command=='launch':
            import urllib.request, json, hashlib, webbrowser, socket
            open_path='/studio.html' if args.view=='studio' else '/links.html' if args.view=='links' else '/'
            expected=hashlib.sha256(str(Path(args.root).resolve()).encode()).hexdigest()
            for port in range(args.port,args.port+20):
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/projects',timeout=.8) as response:current=json.load(response)
                    if current.get('service')=='geology-review/v1' and current.get('workspace_id')==expected and ('multi-vector-studio' if args.view=='studio' else 'linked-region-review') in current.get('features',[]):
                        webbrowser.open(f'http://127.0.0.1:{port}{open_path}?project={args.project}');print('已打开正在运行的核对工具。');return
                except Exception:
                    with socket.socket() as test:
                        try:test.bind(('127.0.0.1',port))
                        except OSError:continue
                    args.port=port;break
            else:parser.error('找不到可用的本机端口')
            if args.background:
                import subprocess, sys, time
                log_path=Path(args.root).resolve().parent/'review-server.log'
                log_path.parent.mkdir(parents=True,exist_ok=True)
                with log_path.open('ab') as log:
                    child=subprocess.Popen([sys.executable,'-u',str(Path(__file__).resolve()),'serve',
                                            '--root',str(Path(args.root).resolve()),'--project',args.project,'--port',str(args.port)],
                                           cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                for _ in range(50):
                    if child.poll() is not None:parser.error(f'服务未能启动，请查看 {log_path}')
                    try:
                        with urllib.request.urlopen(f'http://127.0.0.1:{args.port}/api/projects',timeout=.5) as response:current=json.load(response)
                        if current.get('service')=='geology-review/v1' and current.get('workspace_id')==expected and 'linked-region-review' in current.get('features',[]):
                            url=f'http://127.0.0.1:{args.port}{open_path}?project={args.project}'
                            webbrowser.open(url);print(f'核对服务已在后台运行，可关闭启动窗口。\n{url}');return
                    except Exception:pass
                    time.sleep(.1)
                child.terminate()
                parser.error(f'服务启动超时，请查看 {log_path}')
        serve(args.root,args.project,args.port,open_browser=args.command=='launch',open_path=open_path if args.command=='launch' else '/')

if __name__=='__main__':main()
