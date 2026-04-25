import os
import ollama
def ask_llm(text):
    return ollama.chat(
        model="mistral",
        messages=[
            {
                "role": "system",
                "content": (
                    "Bạn là trợ lý AI. "
                    "Quy tắc bắt buộc: "
                    "1. Chỉ trả lời bằng tiếng Việt. "
                    "2. Tối đa 1 câu, dưới 20 từ. "
                    "3. Trả lời đúng chủ đề câu hỏi. "
                    "4. Không giải thích, không thêm thông tin thừa."
                )
            },
            {
                "role": "user",
                "content": text
            }
        ],
        options={
            "temperature": 0.3,   # thấp = ít hallucinate hơn
            "num_predict": 80,    # giới hạn token output cứng
        }
    )["message"]["content"]