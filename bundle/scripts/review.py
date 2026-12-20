"""Local tennis review. Each invocation uses a separate directory."""
from pathlib import Path
from html import escape
import json
import subprocess
import sys
import tempfile
import webbrowser
from datetime import datetime

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / 'Results'


def preview(folder, data):
    rate = data['pose_detection_rate'] or 0
    swings = data['swings']
    title = escape(data['video']['file'])
    cards = []
    for swing in swings:
        image = f"strip_s{swing['id']:02d}.jpg"
        seconds = swing['time_s']
        metrics = swing.get('metrics') or {}
        note = '关键点不足，需人工复核'
        if swing['pose_quality'] >= 0.65 and metrics:
            elbow = metrics.get('elbow_angle_contact')
            knees = metrics.get('knee_at_contact_avg')
            if elbow is not None and knees is not None:
                note = f'候选击球帧估算 · 持拍侧肘角 {elbow:.0f}°　双膝平均角 {knees:.0f}°'
        cards.append(f"""<section><h2>{int(seconds//60):02d}:{seconds%60:04.1f}　·　{note}</h2>
        <a href="{image}"><img src="{image}" alt="挥拍动作分解"></a></section>""")
    message = '从左至右为准备、引拍、前挥、估计触球、延伸、随挥。点击图片可放大。'
    if not swings:
        message = '缺少可分析的挥拍。请选取动作清晰的片段，或在聊天中指定球员位置和挥拍时间。'
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>网球逐球复盘</title>
    <style>body{{background:#0e201f;color:#f6faf4;max-width:1120px;margin:4vw auto;padding:0 4vw;
    font:16px/1.7 'Microsoft YaHei',sans-serif}}h1{{overflow-wrap:anywhere;font-size:26px}}
    strong{{color:#cefa78}}section{{border-top:1px solid #39534c;margin-top:28px}}
    h2{{font-size:16px}}img{{width:100%;border-radius:8px}}p{{color:#bad2cd}}</style>
    <h1>{title}</h1><strong>候选挥拍 {data['swings_detected']} 次　分解 {len(swings)} 次　扫描帧人体检出率 {rate:.0%}</strong>
    <p>{message}</p><p>时间取自腕速或声音，单机位角度仅供复核。技术评分和建议需结合原片确认。</p>
    {''.join(cards)}</html>"""
    report = folder / 'preview.html'
    report.write_text(page, encoding='utf-8')
    return report


def main():
    interactive = len(sys.argv) == 1
    if interactive:
        import tkinter as tk
        from tkinter import filedialog
        window = tk.Tk()
        window.withdraw()
        video = filedialog.askopenfilename(title='选择网球训练视频', filetypes=[
            ('视频', '*.mp4 *.mov *.avi *.mkv *.m4v *.webm'), ('全部文件', '*.*')])
        window.withdraw()
        if not video:
            return
    else:
        video = sys.argv[1]
    source = Path(video).resolve(strict=True)
    base = ROOT
    base.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=base))
    print('分析目录', folder, flush=True)
    args = sys.argv[2:]
    if interactive:
        from tkinter import messagebox
        if messagebox.askyesno('球员位置', '是否框选球员活动范围？远景或多人场景建议选“是”。\n拖动矩形框包含整个移动范围，回车确认。按 C 使用全画面。', default='no'):
            import cv2
            cap = cv2.VideoCapture(str(source))
            ok, frame = cap.read()
            cap.release()
            if ok:
                height, width = frame.shape[:2]
                scale = min(1, 1000 / width, 620 / height)
                sample = cv2.resize(frame, (int(width*scale), int(height*scale)))
                x,y,w,h = cv2.selectROI("Select player area - Enter to confirm", sample, False, False)
                cv2.destroyAllWindows()
                rows,cols = sample.shape[:2]
                if w >= 20 and h >= 20:
                    args = ['--roi', f'{x/cols},{y/rows},{(x+w)/cols},{(y+h)/rows}']
        print('正在处理视频，完成后会自动打开预览。结果目录', folder, flush=True)
    if any(arg.startswith('--out') for arg in args):
        raise ValueError('分析目录由程序自动分配')
    subprocess.run([sys.executable, '-X', 'utf8', HERE / 'analyze_video.py', source,
                    *args, '--out', folder], check=True)
    result = folder / 'analysis.json'
    if not result.exists():
        raise RuntimeError('姿态模型未就绪，请检查分析日志。')
    data = json.loads(result.read_text(encoding='utf-8'))
    report = preview(folder, data)
    print(report)
    if interactive:
        webbrowser.open(report.as_uri())


if __name__ == '__main__':
    try:
        main()
    except Exception:
        if len(sys.argv) == 1:
            import traceback
            traceback.print_exc()
            input('分析失败，按回车关闭窗口')
            sys.exit(1)
        raise
