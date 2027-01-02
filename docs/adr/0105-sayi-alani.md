# 0105 — Sayı alanına yazı klavye yolundan girer

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-02 |
| **Faz** | 45 |
| **İlgili** | ADR 0010 (fuzzer), ADR 0104 (yazılamayan alan) |

## Bağlam

Android, `inputType="number"` olan alanda klavyeden gelen harfleri atar. Araç metni alana doğrudan koyduğu için (`set_text`)
bu süzgeç atlanıyordu. Uygulama `Integer.parseInt("Aegis…")` ile çöküyor, araç bunu yüksek şiddetle bildiriyordu.

372 uygulamalık turda 13 uygulamada sayı okuma çökmesi var; 7'sinde okunan metin aracın kendi yazdığı deneme metni.

Android 11 ve 14 emülatöründe, gerçek bir uygulamanın formunda `Ab1,2-c3.4x` yazılarak ölçüldü:

| Alan | `set_text` | Klavye yolu (IME) |
|---|---|---|
| Sayı | `Ab1,2-c3.4x` | `1234` |
| Ondalıklı sayı | `Ab1,2-c3.4x` | `123.4` |
| Metin | `Ab1,2-c3.4x` | `Ab1,2-c3.4x` |

UI ağacı alanın türünü vermez. Alan odaklanınca `dumpsys input_method` verir (`mCurrentEditorInfo`, Android 11'de
`mCurrentTextBoxAttribute`).

## Karar

- Bir alana ilk kez rakam dışı metin yazılırken alana dokunulur ve türü okunur. Sonuç koşu boyunca saklanır.
- Sayı, telefon ve tarih/saat türündeki alana rakam dışı metin klavye yolundan yazılır; neyin gireceğine Android karar verir.
  Süzgeci araçta yeniden yazmak seçilmedi: uygulama `android:digits` ile kendi karakter kümesini tanımlayabilir.
- Yalnız rakam ve boş metin eskisi gibi doğrudan yazılır: süzgeçten zaten geçer. Çok büyük sayı ve boş değer denenmeye devam eder.
- Öğrenilen tür motora `input_type` olarak verilir; sonraki denemelerde alana türüne uygun değer seçilir.
- Odak başka alandaysa ya da tür okunamazsa eski yol kullanılır.

## Sınırlar

- Klavye yolu alan başına yaklaşık 1,5–2 saniye sürer, `set_text`'ten yavaştır.
- Klavye yolu cihazın klavyesini uiautomator2'ninkiyle değiştirir; özgün klavye koşu sonunda geri gelir.
- Yatay ekranda türü bilinmeyen alana sorulmaz: klavye bütün ekranı kaplayabilir.
- Boy sınırı ve satır sonu gibi başka süzgeçler bu kararın dışındadır.
