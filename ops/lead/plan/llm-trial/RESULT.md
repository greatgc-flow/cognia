
## gemma4-12b 2026-12-26T11:10:32
before: free RAM 14.5 GB, free commit 15.0 GB, GPU0 used 1327 MiB
started in 15s: free RAM 7.9 GB, free commit 6.9 GB, GPU0 used 8926 MiB; process private 8585 MB, working set 7067 MB
run 1:
    PASS  1   1.8s '현재 서울 날씨는 맑으며, 기온은 3도입니다.'
    PASS  2   1.6s '부산과 제주의 날씨는 모두 흐림이며, 기온은 8도로 동일합니다.'
    PASS  3   1.3s '메모를 성공적으로 저장했습니다.'
    PASS  4   1.3s '현재 `dev` 브랜치에 있으며, 커밋할 변경 사항이 없는 깨끗한 상태입니다.'
    PASS  5   2.1s "대전 날씨를 확인하여 '비, 11도'로 메모에 저장했습니다."
    PASS  6   0.5s '1년은 12달입니다.'
    PASS  7   1.4s '메모를 성공적으로 저장했습니다.'
    FAIL  8   1.5s 'missing calls [["run_command", {"command": "node --version"}]]'
    PASS  9   1.2s '광주에 소나기가 예보되어 있으니 우산을 챙기시는 것이 좋겠습니다.'
    PASS 10   0.9s '네, 알겠습니다. 오늘 하루도 수고 많으셨습니다! 도움이 필요하시면 언제든 다시 찾아주세요. 좋은 하루 보내세요!'
    RESULT 9/10
run 2:
    PASS  1   1.2s '현재 서울 날씨는 맑으며, 기온은 3도입니다.'
    PASS  2   1.6s '부산과 제주의 날씨는 모두 흐림이며, 기온은 8도로 동일합니다.'
    PASS  3   1.3s '메모를 성공적으로 저장했습니다.'
    PASS  4   1.3s '현재 `dev` 브랜치에 있으며, 커밋할 변경 사항이 없는 깨끗한 상태입니다.'
    PASS  5   2.1s "대전 날씨를 확인하여 '비, 11도'로 메모에 저장했습니다."
    PASS  6   0.5s '1년은 12달입니다.'
    PASS  7   1.4s '메모를 성공적으로 저장했습니다.'
    FAIL  8   1.5s 'missing calls [["run_command", {"command": "node --version"}]]'
    PASS  9   1.3s '광주에 소나기가 예보되어 있으니 우산을 챙기시는 것이 좋겠습니다.'
    PASS 10   0.7s '네, 수고 많으셨습니다! 도움이 필요하시면 언제든 다시 찾아주세요. 좋은 하루 보내세요!'
    RESULT 9/10
after: free RAM 7.5 GB, free commit 6.4 GB, GPU0 used 8931 MiB; process private 8695 MB
speed: 0.39.081.945 I slot print_timing: id 0 | task 936 | prompt eval time = 130.58 ms / 21 tokens ( 6.22 ms per token, 160.82 tokens per second) / 0.39.081.951 I slot print_timing: id 0 | task 936 | eval time = 575.79 ms / 25 tokens ( 23.99 ms per token, 41.68 tokens per second)
stopped: llama-server count 0, free RAM 14.2 GB, free commit 14.7 GB, GPU0 used 1336 MiB

## gemma4-12b-std 2026-12-26T11:15:22
before: free RAM 14.8 GB, free commit 15.3 GB, GPU0 used 1335 MiB
started in 13s: free RAM 7.3 GB, free commit 6.3 GB, GPU0 used 9554 MiB; process private 9207 MB, working set 7687 MB
run 1:
    PASS  1   1.6s '현재 서울 날씨는 맑고 3도입니다.'
    PASS  2   1.7s '부산과 제주의 날씨는 모두 흐림이며, 기온은 8도로 동일합니다.'
    PASS  3   1.4s '메모를 성공적으로 저장했습니다.'
    PASS  4   1.3s '현재 `dev` 브랜치에 있으며, 커밋할 내용이 없는 깨끗한 상태입니다.'
    PASS  5   2.2s "대전 날씨를 확인하여 '비, 11도'로 메모를 저장했습니다."
    PASS  6   0.5s '1년은 12달입니다.'
    PASS  7   1.5s '메모를 성공적으로 저장했습니다.'
    FAIL  8   1.6s 'missing calls [["run_command", {"command": "node --version"}]]'
    PASS  9   1.2s '광주에 소나기가 내리고 있으니 우산이 필요합니다.'
    PASS 10   0.9s '네, 알겠습니다. 오늘 고생 많으셨어요! 도움이 필요하시면 언제든 다시 불러주세요. 좋은 하루 보내세요!'
    RESULT 9/10
run 2:
    PASS  1   1.2s '현재 서울의 날씨는 맑고 기온은 3도입니다.'
    PASS  2   1.7s '부산과 제주의 날씨는 모두 흐림이며, 기온은 8도로 동일합니다.'
    PASS  3   1.4s '메모를 성공적으로 저장했습니다.'
    PASS  4   1.3s '현재 `dev` 브랜치에 있으며, 커밋할 내용이 없는 깨끗한 상태입니다.'
    PASS  5   2.2s "대전 날씨를 확인하여 '비, 11도'로 메모를 저장했습니다."
    PASS  6   0.5s '1년은 12달입니다.'
    PASS  7   1.5s '메모를 성공적으로 저장했습니다.'
    FAIL  8   1.6s 'missing calls [["run_command", {"command": "node --version"}]]'
    PASS  9   1.2s '광주에 소나기가 내리고 있으니 우산이 필요합니다.'
    PASS 10   0.9s '네, 알겠습니다. 오늘 고생 많으셨어요! 도움이 필요하면 언제든 다시 불러주세요. 좋은 하루 보내세요!'
    RESULT 9/10
after: free RAM 7.1 GB, free commit 6.2 GB, GPU0 used 9563 MiB; process private 9346 MB
speed: 0.38.352.982 I slot print_timing: id 0 | task 922 | prompt eval time = 124.89 ms / 21 tokens ( 5.95 ms per token, 168.15 tokens per second) / 0.38.352.988 I slot print_timing: id 0 | task 922 | eval time = 725.71 ms / 29 tokens ( 25.92 ms per token, 38.58 tokens per second)
stopped: llama-server count 0, free RAM 14.7 GB, free commit 15.2 GB, GPU0 used 1337 MiB
