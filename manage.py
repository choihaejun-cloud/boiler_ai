"""계정 관리 CLI.
  python manage.py add-user <id> <worker|admin>     (비밀번호는 입력창에서 받는다)
  python manage.py seed-demo                        (admin / worker 데모 계정)
  python manage.py add-doc <txt파일>                (admin 명의로 문서 등록: 시연 준비용)
"""
import getpass
import sys

import auth
import config
import db


def main(argv):
    db.init_db(config.DB_PATH)
    if argv[:1] == ["seed-demo"]:
        db.add_user(config.DB_PATH, "admin", "admin", auth.hash_password("admin1234!"))
        db.add_user(config.DB_PATH, "worker", "worker", auth.hash_password("worker1234!"))
        print("데모 계정을 만들었습니다: admin / admin1234!  ,  worker / worker1234!  (실제로 쓸 때는 반드시 바꾸세요)")
    elif argv[:1] == ["add-user"] and len(argv) == 3 and argv[2] in ("worker", "admin"):
        pw = getpass.getpass("비밀번호: ")
        db.add_user(config.DB_PATH, argv[1], argv[2], auth.hash_password(pw))
        print(f"계정을 저장했습니다: {argv[1]} ({argv[2]})")
    elif argv[:1] == ["add-doc"] and len(argv) == 2:
        from pathlib import Path
        import rag
        from embedder import get_embedder
        from errors import AppError
        p = Path(argv[1])
        try:
            r = rag.register_document(config.DB_PATH, rag.VectorStore(config.CHROMA_DIR), get_embedder(), p.name,
                                      p.read_bytes(), "admin")
            print(f"등록 완료: {r['doc_name']} (청크 {r['chunks']}개)")
        except AppError as e:
            print(f"[{e.code}] {e.message}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
