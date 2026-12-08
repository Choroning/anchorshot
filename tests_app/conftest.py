import os
import tempfile

# Isolate test data and keep tests offline (no OpenTimestamps calls).
os.environ["ANCHORSHOT_DATA"] = tempfile.mkdtemp(prefix="anchorshot-test-")
os.environ["ANCHORSHOT_OTS"] = "0"
os.environ["ANCHORSHOT_TRUSTMARK"] = "0"
os.environ["ANCHORSHOT_OCSP"] = "0"
os.environ["ANCHORSHOT_WEATHER"] = "0"
os.environ.pop("OPENAI_API_KEY", None)
os.environ["ANCHORSHOT_DEEP_INLINE"] = "1"  # 깊은 확인을 스레드 대신 바로 돌려 결과를 확인한다
