"""Local queue alerts. Optional SMTP over TLS, never expose credentials to clients."""
from email.message import EmailMessage
import os
import smtplib
import ssl


def configured():
    return all(os.getenv("GF_SMTP_"+key) for key in ("HOST","USER","PASSWORD","TO"))


def notify(job,failures):
    if not configured():
        return "仅本机提醒"
    try:
        host=os.environ["GF_SMTP_HOST"]
        port=int(os.getenv("GF_SMTP_PORT","465"))
        user=os.environ["GF_SMTP_USER"]
        mail=EmailMessage()
        mail["From"]=os.getenv("GF_SMTP_FROM") or user
        mail["To"]=os.environ["GF_SMTP_TO"]
        mail["Subject"]=f"GF 采集任务 #{job} 连续失败 {failures} 次"
        mail.set_content("该任务已停止自动执行。请在 GF 采集控制台查看原因并重新执行。")
        tls=ssl.create_default_context()
        if port==465:
            client=smtplib.SMTP_SSL(host,port,timeout=12,context=tls)
        else:
            client=smtplib.SMTP(host,port,timeout=12)
        with client:
            if port!=465:
                client.starttls(context=tls)
            client.login(user,os.environ["GF_SMTP_PASSWORD"])
            if client.send_message(mail):
                return "部分地址发送失败"
        return "邮件已提交"
    except Exception:
        return "邮件发送失败，请检查 SMTP 设置"
