"""允许使用 python -m awe 启动命令。"""
from .cli import main


def run():
    return main()


if __name__=='__main__':run()
