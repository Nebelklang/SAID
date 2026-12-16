"""Static WebUI choices. Importing the catalog never probes paths or loads a model.

Pins use upstream LFS SHA-256 or SHA-256 of revision-specific config bytes
verified against the Git blob ID. Local OCR paths share the Reader root.
"""
from said._display_copy import messages as _said_display_copy

# (relative upstream name, byte count, SHA-256). Exclude executable model code.
from said.text.print_translation import MODEL_KEY, REVISION, WEIGHTS

_OCR = ("pp-ocrv6", "PP-OCRv6 · Small Det + Medium Rec", "ocr")
_OCR_NOTE = _said_display_copy['core.texture_models.message_1']
_PRESETS = (
    (
        "baidu-unlimited-svg",
        "Baidu Unlimited-SVG",
        "svg",
        "baidu/Unlimited-SVG",
        "b639846504cd82058351bd2db65da17c4a848b6c",
        _said_display_copy['core.texture_models.message_3'],
        "",
        (),
        (
            (
                "config.json",
                2898,
                "3e2add1fd92fdb163f02be3af1ae9b765f3e1bf3cd018ea0b6fbce9207ca3f7f",
            ),
            (
                "configuration.json",
                76,
                "7f5e4dab8f262b1731914cb110764c86dbfc0459a136de7cc3ae4ae375edc828",
            ),
            (
                "model-00001-of-000001.safetensors",
                6672547088,
                "50b172bc0f6537cb5c941f3fd0e449e0a96758f2dafde79d42799c648f818cdc",
            ),
            (
                "model.safetensors.index.json",
                257611,
                "7176cc8c588a0f1e0bd4736f6dc0f507520adf197f0380d13a2aea3e4fcd2695",
            ),
            (
                "processor_config.json",
                460,
                "0fe7ba9aa6b967a90e4af40d43c8030cbdd3dbcfbb387b8907625d5e54f0dbbe",
            ),
            (
                "special_tokens_map.json",
                801,
                "ab4bd57ce17d62e39e0a39e739de1e407484f090f0b2c7e391312bca7a5b061a",
            ),
            (
                "tokenizer.json",
                10350376,
                "1c48b414abc79b697aeda45882188988393557ac349850e684fa1cd5c47304ad",
            ),
            (
                "tokenizer_config.json",
                760325,
                "6c0effa3f079bc97fb363e3813c0d272adde38d6c8645a06e0e1d554fef87f94",
            ),
        ),
    ),
    (
        "starvector-1b-im2svg",
        _said_display_copy['core.texture_models.message_4'],
        "svg",
        "starvector/starvector-1b-im2svg",
        "380ab95d25a8e9ab1dc825debe238b4953ae13b9",
        _said_display_copy['core.texture_models.message_5'],
        "",
        (),
        (
            (
                "added_tokens.json",
                99,
                "f2d12193cf6bc447b4aed1f22fdf45d1de60b21b0734e4c0916907ad2ced699e",
            ),
            (
                "config.json",
                922,
                "bf664b453b718e559dec76f4c7ab294c7ffd6ce1ac24794dca874b8ec03898de",
            ),
            (
                "merges.txt",
                441810,
                "303127a244b0078878156c17229f36d11b7a3a3f8e47b7cfdbb304ff46be5030",
            ),
            (
                "model-00001-of-00002.safetensors",
                4995740600,
                "bea3a2add4a0107ae405391eaaefd7b95339d33b1ad98ed87862716ebdc02c20",
            ),
            (
                "model-00002-of-00002.safetensors",
                146964720,
                "c71c1a94c42a1408f4a75e519814f10005061a0a81a3c87f0f136d475fa916b6",
            ),
            (
                "model.safetensors.index.json",
                65681,
                "4e2239e0c4da540f625207b2ef1abaddc4bf1504d6b4f023d66979637d4546e5",
            ),
            (
                "preprocessor_config.json",
                205,
                "b8830fd041a6527b6c913885551714396cd524f62ee9c15bcb49945de1214613",
            ),
            (
                "processor_config.json",
                194,
                "fb904bfccb24eb65c5b249ef73fa757e2b2d21758ec33d5a13a39cc78341c994",
            ),
            (
                "special_tokens_map.json",
                1012,
                "f67ded3cf1e132e0d3430c08047b73f4e0ed589e8990806f3ab682d6aa4d7f42",
            ),
            (
                "tokenizer.json",
                3475977,
                "677ed0fa17c754ab4bdd575102360f7e508051c88d4eb1c73bec0643077248a2",
            ),
            (
                "tokenizer_config.json",
                4941,
                "e6f6894916d1f895abde80153ded570874b044c9b9558bc501140a9b6007bcb9",
            ),
            (
                "vocab.json",
                776993,
                "20175afb9f164fad4829aca2279f8df7eeff1e2e3f671378aaa287a740aff09f",
            ),
        ),
    ),
    (
        "qwen-image-layered",
        "Qwen Image Layered",
        "layers",
        "Qwen/Qwen-Image-Layered",
        "8f0ca708dfff6ba1dd5f2d85d78f8c108a040bcf",
        _said_display_copy['core.texture_models.message_6'],
        "",
        (),
        (
            (
                "model_index.json",
                515,
                "bf93009713ea70899267db47ae7fa06b540236733c82d57908fe7ec47d28507a",
            ),
            (
                "processor/added_tokens.json",
                605,
                "58b54bbe36fc752f79a24a271ef66a0a0830054b4dfad94bde757d851968060b",
            ),
            (
                "processor/chat_template.json",
                1049,
                "94174d7176c52a7192f96fc34eb2cf23c7c2059d63cdbfadca1586ba89731fb7",
            ),
            (
                "processor/merges.txt",
                1671853,
                "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
            ),
            (
                "processor/preprocessor_config.json",
                572,
                "29d27c703e5186231bc2ca07a876738a9f67ef5cb300ea2f72cf4048170d090d",
            ),
            (
                "processor/special_tokens_map.json",
                613,
                "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
            ),
            (
                "processor/tokenizer.json",
                11421896,
                "9c5ae00e602b8860cbd784ba82a8aa14e8feecec692e7076590d014d7b7fdafa",
            ),
            (
                "processor/tokenizer_config.json",
                7297,
                "25b69e8537bdfad786fe0830bc02d33d9daffdb9186cfb71c86805703abb8465",
            ),
            (
                "processor/vocab.json",
                2776833,
                "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
            ),
            (
                "scheduler/scheduler_config.json",
                482,
                "62feb23bf1a8a59695435a23caed6cd073d6ed5b1175e15d1e937ec8c055ef1a",
            ),
            (
                "text_encoder/config.json",
                1489,
                "dd3751d7ec57b72c4ec75a7fdd700da066222904640001954fa1448b4b3271fe",
            ),
            (
                "text_encoder/generation_config.json",
                244,
                "17cc73e9565fe274e743aab774d5cae090b8a9d2e90079cf1b6cd1c79885baa7",
            ),
            (
                "text_encoder/model-00001-of-00004.safetensors",
                4968243304,
                "d725335e4ea2399be706469e4b8807716a8fa64bd03468252e9f7acf2415fee4",
            ),
            (
                "text_encoder/model-00002-of-00004.safetensors",
                4991495816,
                "b1830db6908dcc76df3a71492acbcf2b8cac130114cf1f3c2d9edae8de8c6de3",
            ),
            (
                "text_encoder/model-00003-of-00004.safetensors",
                4932751040,
                "09c1807c6d00d7cab94f7db39d4c02ebb8537225ccde383861ac48db97945aa6",
            ),
            (
                "text_encoder/model-00004-of-00004.safetensors",
                1691924384,
                "5dd068336d14d45ffb43cef374d286cc6ba9d8741b028f90a7d040d847961f4a",
            ),
            (
                "text_encoder/model.safetensors.index.json",
                57619,
                "3067e9b0f35596ff3426a0d0ec8c982a51fa1e110c4fc30dcf3be9ea37409df6",
            ),
            (
                "tokenizer/added_tokens.json",
                605,
                "58b54bbe36fc752f79a24a271ef66a0a0830054b4dfad94bde757d851968060b",
            ),
            (
                "tokenizer/merges.txt",
                1671853,
                "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
            ),
            (
                "tokenizer/special_tokens_map.json",
                613,
                "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
            ),
            (
                "tokenizer/tokenizer_config.json",
                7256,
                "2f58f4bbd7bbce15d683f525954ef3a92cd82f5e06415a9c513859bf8ab72436",
            ),
            (
                "tokenizer/vocab.json",
                3383407,
                "87a257b04b17642a0688c98cd1df89c398bda4fee532d6f88b38a659ecb4ac8d",
            ),
            (
                "transformer/config.json",
                424,
                "74f0a7be28597c3331c7fd1198a6094f64470281d380d7b7d66e14582a1ef3e2",
            ),
            (
                "transformer/diffusion_pytorch_model-00001-of-00005.safetensors",
                9973590992,
                "87ae7a48b40c19a5892561a7a85db6b0ecdd7511d7f22c5e3858e9b3d989f0b7",
            ),
            (
                "transformer/diffusion_pytorch_model-00002-of-00005.safetensors",
                9987326072,
                "e6c0ceb312b751cdbe223df67c1418d9034842498366259839c0be9d3823e785",
            ),
            (
                "transformer/diffusion_pytorch_model-00003-of-00005.safetensors",
                9987307440,
                "06209de9a20b09e8614cea33f977d5f1b11971d830bffaf62d699a72910d434f",
            ),
            (
                "transformer/diffusion_pytorch_model-00004-of-00005.safetensors",
                9930685712,
                "24170259dd8c0f6720cae06a545108125f4fa41079f12f49ac3ce05d16806f85",
            ),
            (
                "transformer/diffusion_pytorch_model-00005-of-00005.safetensors",
                982130472,
                "54095afda4f5b117d66bb6db14123b069678aeff7c665f485524c4fea5e8c1ce",
            ),
            (
                "transformer/diffusion_pytorch_model.safetensors.index.json",
                198992,
                "5f9621e56b8b12188786a787cbb1420c5b5aaf6096ff80031fad6d68681b7107",
            ),
            (
                "vae/config.json",
                753,
                "438ecd28c4c248b83d1d3adfbf8e6c9405ec3c4e0a20539cd43e28a830430a2b",
            ),
            (
                "vae/diffusion_pytorch_model.safetensors",
                253817336,
                "06520463778e64dca1039c7447890065ee220bc408d15412182e5c3e06f304f1",
            ),
        ),
    ),
    (
        "sam2-1-hiera-small",
        "SAM 2.1 Hiera Small",
        "mask",
        "facebook/sam2.1-hiera-small",
        "ee5bba1d82bb8749febdf90f45e84b687142ba03",
        _said_display_copy['core.texture_models.message_7'],
        "",
        (),
        (
            (
                "config.json",
                5698,
                "97ff9f65b76d107acda4247885f0a5555d0048850ae3c5f97183df289aaecde9",
            ),
            (
                "model.safetensors",
                184305280,
                "0a4067b11ce1e23d5229203f11c718a823060d15a4b23fa2372a7d4b77cbbc60",
            ),
            (
                "preprocessor_config.json",
                683,
                "6ebf229ee259368ce4a8d4f2fe893a72b053023710853e257253939e601f583d",
            ),
            (
                "processor_config.json",
                95,
                "f8a68e865cfad115c1c2763f3d93eca7b1c622da06da2a9273eb437fb2389b6d",
            ),
            (
                "video_preprocessor_config.json",
                705,
                "9fccfe5f464ec38c2f236d0e6a68e95511c80c22132fc2fa4b9f7b65f24fad95",
            ),
        ),
    ),
    (
        "flux-1-fill-dev",
        "FLUX.1 Fill dev",
        "inpaint",
        "black-forest-labs/FLUX.1-Fill-dev",
        "7326a96224b2513681b5d97281c83af967926bb6",
        _said_display_copy['core.texture_models.message_8'],
        "",
        (
            "flux1-fill-dev.safetensors",
            "ae.safetensors",
        ),
        (),
    ),
    (
        "qwen-image-2-1",
        "Qwen Image 2.1",
        "inpaint",
        "Qwen/Qwen-Image-2.1",
        "d26bb61231c349cf6b7896fa83353113880e1ba3",
        _said_display_copy['core.texture_models.message_9'],
        "",
        (),
        (
            (
                "model_index.json",
                447,
                "cf1ecd104ea090855d60d8cec0895c1e9d6ee41b2f87e231b678beecd1cf7809",
            ),
            (
                "processor/added_tokens.json",
                707,
                "c0284b582e14987fbd3d5a2cb2bd139084371ed9acbae488829a1c900833c680",
            ),
            (
                "processor/chat_template.jinja",
                5292,
                "3636d0f0bd6bef02654cdffdc447b79cb2cef8ab02cc75267345946291a489e4",
            ),
            (
                "processor/merges.txt",
                1671853,
                "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
            ),
            (
                "processor/preprocessor_config.json",
                782,
                "93585062a80db5e8ca038efc7726a3e6411d9db948472d81d63c6303993be8c5",
            ),
            (
                "processor/special_tokens_map.json",
                613,
                "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd",
            ),
            (
                "processor/tokenizer.json",
                11422654,
                "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
            ),
            (
                "processor/tokenizer_config.json",
                5445,
                "81ec7bb9530159b326c0bef1d0b6c33d392090524014ea3f0123a3c1eb9c2af5",
            ),
            (
                "processor/video_preprocessor_config.json",
                817,
                "59c5c9eb52182eb14c06ffb10ca9effd29adce5f238a95de23ca14a38dbd2cb1",
            ),
            (
                "processor/vocab.json",
                2776833,
                "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
            ),
            (
                "scheduler/scheduler_config.json",
                485,
                "5895f3a167c14a967fe9ac70c64924ae5acc79799e0679fd12907e594a713cd1",
            ),
            (
                "text_encoder/config.json",
                1517,
                "6001331949f7f86ab6d791a80b12246d4f8da5159fa08c3e62368a39f36d63a9",
            ),
            (
                "text_encoder/generation_config.json",
                213,
                "4d9818c3d27895c0058828a5f68bc7a4de80c3ae1bcdac90936ce24178063f59",
            ),
            (
                "text_encoder/model-00001-of-00004.safetensors",
                4998056552,
                "dde00291b5f7fb92013895310a3da0ddba78674df9f10d505d375243dc01fc6f",
            ),
            (
                "text_encoder/model-00002-of-00004.safetensors",
                4915962464,
                "9047faccc0a6d98496a52d55f27be1c94a9c259d1e283fbea0128d054a948d42",
            ),
            (
                "text_encoder/model-00003-of-00004.safetensors",
                4915962496,
                "8c54187654c0176b73ae73785bf791dc9a14c9df7fb4310083a09d42048cb57e",
            ),
            (
                "text_encoder/model-00004-of-00004.safetensors",
                2704357976,
                "5311532aaaeae3259eb6a7b2c600636be1159adf7ded35f53579f7d0e7d43cdd",
            ),
            (
                "text_encoder/model.safetensors.index.json",
                67795,
                "859146bff8db1d617fca8b457a5223edff963bb70076b3645f2189fe0540a147",
            ),
            (
                "transformer/config.json",
                370,
                "56ae3281c4e6c2d1aa3658252d187488071815fd79bef15808bb0205fc1a2241",
            ),
            (
                "transformer/diffusion_pytorch_model-00001-of-00002.safetensors",
                9968332504,
                "9e6bc2d641e67bf277895ea8777141044a38f3edb7101bc469b2961dd7c36b4b",
            ),
            (
                "transformer/diffusion_pytorch_model-00002-of-00002.safetensors",
                4261951904,
                "3aaf234dcbe128530479735854a346b5e3e66283b7c11db56f836bbd1c13ebaa",
            ),
            (
                "transformer/diffusion_pytorch_model.safetensors.index.json",
                30283,
                "17987f6623b1c814d0ef55a137d99142b7b3b040eb1bf241b5575dd35af803a2",
            ),
            (
                "vae/config.json",
                2079,
                "9785d527b278cb8b210e9f48a8028d92a4190968ce7e24c8fc85d9d1b82f6ba2",
            ),
            (
                "vae/diffusion_pytorch_model.safetensors",
                1350989512,
                "a07a1b7c4ee2966a1b3bdc37de9b4f983d56937e46619f709a80b6e490675417",
            ),
        ),
    ),
    (
        *_OCR,
        "PaddlePaddle/PP-OCRv6_small_det_onnx",
        "28fe5895c24fd108c19eb3e8479f4ab385fbfc62",
        _OCR_NOTE,
        "small_det/",
        (),
        (
            (
                "inference.onnx",
                9880512,
                "d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e",
            ),
            (
                "inference.yml",
                885,
                "193f435274bf9f0b5f71a929bbfbcf148282df7e633b34e7c373e8f44741b516",
            ),
        ),
    ),
    (
        *_OCR,
        "PaddlePaddle/PP-OCRv6_medium_rec_onnx",
        "50c7eacafc52fa7bcf4194e8cd08e46f8558504b",
        _OCR_NOTE,
        "medium_rec/",
        (),
        (
            (
                "inference.onnx",
                76554979,
                "9c09abf0957f7968c7586464b7397b84ad2387a0497a351af40e9acc71b673ba",
            ),
            (
                "inference.yml",
                150580,
                "991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129",
            ),
        ),
    ),
    (
        "comic-text-detector-onnx",
        "Comic Text Detector · ONNX",
        "mask",
        "mayocream/comic-text-detector-onnx",
        "a5d67ec772adef819ef5b0e7aa701fcf4c8bf74a",
        _said_display_copy['core.texture_models.message_10'],
        "",
        (),
        (
            (
                "comic-text-detector.onnx",
                94669756,
                "1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f",
            ),
        ),
    ),
    (
        "comic-text-segmenter-yolov8m",
        "Comic Text Segmenter · YOLOv8m",
        "mask",
        "ogkalu/comic-text-segmenter-yolov8m",
        "5aff9096ce0c892cefe3aca07440cff9b482e30f",
        _said_display_copy['core.texture_models.message_11'],
        "",
        ("comic-text-segmenter.pt",),
        (),
    ),
    (
        "sd-1-5-inpainting",
        "Stable Diffusion 1.5 Inpainting · FP16",
        "inpaint",
        "stable-diffusion-v1-5/stable-diffusion-inpainting",
        "8a4288a76071f7280aedbdb3253bdb9e9d5d84bb",
        _said_display_copy['core.texture_models.message_12'],
        "",
        (),
        (
            (
                "feature_extractor/preprocessor_config.json",
                342,
                "2a1da83b5e1032aaeef397552ddb408dca0d8cd1dc58f61bf6abf38d6f33a0a2",
            ),
            (
                "model_index.json",
                548,
                "636d700de8970a70f02b91d433ad949dc2ceb750f39ba0cf2cf39ef0b0b9d1e4",
            ),
            (
                "safety_checker/config.json",
                4777,
                "d69bd41b02b5e8f4d3b148871ce03b1eaf108467ee3c505fe67b5b814ca3109e",
            ),
            (
                "safety_checker/model.fp16.safetensors",
                608018440,
                "08902f19b1cfebd7c989f152fc0507bef6898c706a91d666509383122324b511",
            ),
            (
                "scheduler/scheduler_config.json",
                313,
                "8b457848b74deeeab2a967b75048dd2cb6f393cfc17751eca1b5ec655cff0183",
            ),
            (
                "text_encoder/config.json",
                617,
                "845df614cb9327ae7bbea027316246fae917827407da6df13572e41b5f93b4cc",
            ),
            (
                "text_encoder/model.fp16.safetensors",
                246144864,
                "77795e2023adcf39bc29a884661950380bd093cf0750a966d473d1718dc9ef4e",
            ),
            (
                "tokenizer/merges.txt",
                524619,
                "9fd691f7c8039210e0fced15865466c65820d09b63988b0174bfe25de299051a",
            ),
            (
                "tokenizer/special_tokens_map.json",
                472,
                "c4864a9376a8401918425bed71fc14fc0e81f9b59ec45c1cf96cccb2df508eac",
            ),
            (
                "tokenizer/tokenizer_config.json",
                806,
                "00439066fcba73de57644cf41e4e3b9f2dbb09d7f3fc2005898ba52399045882",
            ),
            (
                "tokenizer/vocab.json",
                1059962,
                "e089ad92ba36837a0d31433e555c8f45fe601ab5c221d4f607ded32d9f7a4349",
            ),
            (
                "unet/config.json",
                748,
                "669f6581087fac5b16c44e42c58b359a35eadf2af5691d7945480bd7ceac8e6d",
            ),
            (
                "unet/diffusion_pytorch_model.fp16.safetensors",
                1719154104,
                "24b788b4a777748377cc20364eea4ae113c8c42f4468c16bc8c02fdae5492af9",
            ),
            (
                "vae/config.json",
                552,
                "4cd0ce4803567837175fbb8412689fe77d069c1ef8171beb83979db309a8bad5",
            ),
            (
                "vae/diffusion_pytorch_model.fp16.safetensors",
                167335342,
                "4fbcf0ebe55a0984f5a5e00d8c4521d52359af7229bb4d81890039d2aa16dd7c",
            ),
        ),
    ),
)


def _sources():
    yield from _PRESETS
    # Keep the original local quant/ and model/ layout. Only the transformer
    # weights change. The upstream sharded transformer index does not apply.
    layered = next(row for row in _PRESETS if row[0] == "qwen-image-layered")
    key = "qwen-image-layered-q4-k-m"
    name = "Qwen Image Layered · Q4_K_M"
    note = _said_display_copy['core.texture_models.message_2']
    yield (
        key,
        name,
        "layers",
        "unsloth/Qwen-Image-Layered-GGUF",
        "c83e10072f369c67db4a88c71ee63871b6b4ad90",
        note,
        "quant/",
        (),
        (
            (
                "qwen-image-layered-Q4_K_M.gguf",
                13244770944,
                "e6a107938afde32c4ded0076434cb922ce184e1547af5cccba30359ba4d82176",
            ),
        ),
    )
    shared = tuple(
        pin
        for pin in layered[-1]
        if not pin[0].startswith("transformer/") or pin[0] == "transformer/config.json"
    )
    yield (key, name, "layers", layered[3], layered[4], note, "model/", (), shared)


def texture_presets():
    """Return fresh JSON-ready data. Empty files indicate local selection only."""
    presets = {}
    for key, name, task, repo, revision, note, prefix, markers, pins in _sources():
        files = [
            {
                "filename": prefix + path,
                "size": size,
                "sha256": digest,
                "url": f"https://huggingface.co/{repo}/resolve/{revision}/{path}",
            }
            for path, size, digest in pins
        ]
        # A single installation root may span multiple independently pinned repositories.
        if key in presets:
            bundle = presets[key]
            bundle["repository"] += " + " + repo
            bundle["revision"] += "+" + revision
            bundle["files"].extend(files)
            bundle["markers"].extend(item["filename"] for item in files)
            continue
        presets[key] = {
            "id": key,
            "name": name,
            "task": task,
            "repository": repo,
            "revision": revision,
            "note": note,
            "files": files,
            "markers": list(markers) or [item["filename"] for item in files],
        }
    presets[MODEL_KEY] = {
        "id": MODEL_KEY,
        "name": "NLLB-200 · 1.3B CT2 int8",
        "task": "print-translation",
        "repository": "OpenNMT/nllb-200-distilled-1.3B-ct2-int8",
        "revision": REVISION,
        "files": [],
        "markers": list(WEIGHTS),
        "note": _said_display_copy['core.texture_models.message_13'],
    }
    return list(presets.values())
