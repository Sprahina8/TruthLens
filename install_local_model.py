"""Fetch only pinned model data into the private application directory."""
import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parent/".local-nlp"
REVISION="e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
REPO="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_DIR=ROOT/REVISION
FILES={
    "tokenizer.json":"2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
    "onnx/model_quint8_avx2.onnx":"98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
}


def install():
    MODEL_DIR.mkdir(exist_ok=True,parents=True)
    for name,digest in FILES.items():
        path=MODEL_DIR/Path(name).name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==digest:
            continue
        temp=path.with_suffix(".part")
        check=hashlib.sha256()
        with urlopen(f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}",timeout=100) as r,temp.open("wb") as f:
            while chunk:=r.read(1024*1024):
                if f.tell()+len(chunk)>130_000_000:
                    raise ValueError("模型文件过大")
                f.write(chunk)
                check.update(chunk)
        if check.hexdigest()!=digest:
            raise ValueError("模型校验失败")
        os.replace(temp,path)
        print(path.name,path.stat().st_size,flush=True)


if __name__=="__main__":
    install()
