// SAID's Drama 3 speech.cpp layout adapter. Included inside GgufTensorSource.
// Reuse the original file's storage. Only packed or permuted views own bytes.
void bind_speech_layout() {
    using S = std::string;
    using Shape = std::vector<int64_t>;
    const auto orig = std::move(infos_);
    const auto names = std::move(info_by_name_);
    infos_.clear();
    info_by_name_.clear();
    auto src = [&](const S & key) -> const GgufTensorInfo & {
        if (!names.count(key)) throw std::runtime_error("Missing speech tensor " + key);
        return orig.at(names.at(key));
    };
    auto bytes = [&](const GgufTensorInfo & t) { return require_data_range(t).first; };
    auto store = [&](GgufTensorInfo t, const S & key) {
        t.logical_name = key;
        if (t.owned) t.byte_size = t.owned->size();
        validate_raw_tensor_byte_size(key, shape_from_dims(t.shape), t.type, t.byte_size);
        if (!info_by_name_.emplace(key, infos_.size()).second) throw std::runtime_error("Duplicate speech binding");
        infos_.push_back(std::move(t));
    };
    auto bind = [&](const S & key, const S & physical, Shape shape = {}) {
        auto t = src(physical);
        if (!shape.empty()) t.shape = shape;
        store(t, key);
    };
    auto pack = [](GgufTensorInfo & t, size_t n) {
        t.owned = std::make_shared<std::vector<std::byte>>(n);
        return t.owned->data();
    };
    auto check = [](bool ok) {
        if (!ok) throw std::runtime_error("Unsupported speech tensor layout");
    };
    auto norm = [&](const S & key, const S & physical) {
        auto t = src(physical);
        check(t.type == GGML_TYPE_F32);
        auto * dst = pack(t, t.byte_size);
        auto * p = bytes(src(physical));
        for (size_t j=0; j<t.byte_size; j+=4) {
            float v;
            std::memcpy(&v,p+j,4);
            v -= 1.0f;
            std::memcpy(dst+j,&v,4);
        }
        store(t,key);
    };
    auto fuse = [&](const S & key, const S & prefix, bool interleave, bool gate) {
        auto t = src(prefix + "attn_q");
        check(t.shape.size()==2 && t.shape[0]>0 && t.shape[1]>0);
        auto row = t.byte_size / t.shape[0];
        check(row>0 && row<=65536 && t.byte_size==row*t.shape[0]);
        auto out_rows = interleave ? 8192 : gate ? 9216 : 3072;
        auto * dst = pack(t, row * out_rows);
        int current = 0;
        auto add = [&](const S & name, int first, int count) {
            const auto & part = src(prefix + name);
            check(part.type==t.type && part.shape.size()==2 && part.shape[1]==t.shape[1] &&
                  first+count<=part.shape[0] && current+count<=out_rows && part.byte_size==row*part.shape[0]);
            std::memcpy(dst+current*row,bytes(part)+first*row,count*row);
            current += count;
        };
        if (interleave) {
            for (int h=0; h<16; ++h) {
                add("attn_q",h*256,256);
                add("attn_gate",h*256,256);
            }
        } else {
            add("attn_q",0,gate?4096:1024);
            if (gate) add("attn_gate",0,4096);
            add("attn_k",0,gate?512:1024);
            add("attn_v",0,gate?512:1024);
        }
        check(current==out_rows);
        t.shape[0]=out_rows;
        store(t,key);
    };
    const S model="model_weights/", lm=model+"model.language_model.";
    bind(lm+"embed_tokens.weight","token_embd");
    norm(lm+"norm.weight","output_norm");
    bind(model+"lm_head.weight","output");
    for (int i=0;i<40;++i) {
        const S p="blk."+std::to_string(i)+".", l=lm+"layers."+std::to_string(i)+".";
        norm(l+"input_layernorm.weight",p+"attn_norm");
        norm(l+"post_attention_layernorm.weight",p+"post_attn_norm");
        if ((i+1)%4==0) {
            const S a=l+"self_attn.";
            fuse(a+"q_proj.weight",p,true,true);
            for (const S k: {"k","v"}) bind(a+k+"_proj.weight",p+"attn_"+k);
            for (const S k: {"q","k"}) norm(a+k+"_norm.weight",p+"attn_"+k+"_norm");
            bind(a+"o_proj.weight",p+"attn_output");
        } else {
            const S a=l+"linear_attn.";
            bind(a+"A_log",p+"ssm_a_log");
            bind(a+"dt_bias",p+"ssm_dt_bias");
            bind(a+"conv1d.weight",p+"ssm_conv1d",{8192,1,4});
            for (const S k: {"qkv","a","b","z"}) bind(a+"in_proj_"+k+".weight",p+"ssm_in_"+k);
            bind(a+"norm.weight",p+"ssm_norm");
            bind(a+"out_proj.weight",p+"ssm_out");
        }
        const S m=l+"mlp.";
        bind(m+"gate.weight",p+"ffn_gate_inp");
        bind(m+"shared_expert_gate.weight",p+"ffn_gate_inp_shexp",{1,2048});
        for (const S k: {"gate","up","down"}) {
            bind(m+"experts."+k+"_proj.weight",p+"ffn_"+k+"_exps");
            bind(m+"shared_expert."+k+"_proj.weight",p+"ffn_"+k+"_shexp");
        }
    }
    bind(model+"audio_decoder.codebook_embeddings.weight","ad.codebook_embd");
    for (int i=0;i<13;++i) {
        const bool shared=i<4;
        const S idx=std::to_string(shared?i:i-4);
        const S p=(shared?"ad.shared.":"ad.layer.")+idx+".";
        const S l=model+(shared?"audio_decoder_mtp_shared.":"audio_decoder_mtp.")+"layers."+idx+".";
        if (!shared) bind(model+"audio_decoder_mtp.heads."+idx+".weight","ad.head."+idx);
        bind(l+(shared?"semantic_embedding.weight":"codebook_embedding.weight"),p+"embd");
        bind(l+"eh_proj.weight",p+"eh_proj");
        for (const S k: {"enorm","hnorm"}) norm(l+k+".weight",p+k);
        norm(l+"final_layernorm.weight",p+"final_norm");
        const S a=l+"transformer_layer.";
        for (const S k: {"attention","ffn"}) norm(a+k+"_norm.weight",p+(k=="attention"?"attn_norm":"ffn_norm"));
        for (const S k: {"q","k"}) norm(a+"attention."+k+"_norm.weight",p+"attn_"+k+"_norm");
        fuse(a+"attention.wqkv.weight",p,false,true);
        bind(a+"attention.wo.weight",p+"attn_output");
        bind(a+"feed_forward.w1.weight",p+"ffn_gate");
        bind(a+"feed_forward.w2.weight",p+"ffn_down");
        bind(a+"feed_forward.w3.weight",p+"ffn_up");
    }
    const S codec="codec_weights/", q=codec+"quantizer.";
    auto transformer = [&](const S & name,const S & physical,int layers) {
        bind(name+"norm.weight",physical+"norm");
        for (int i=0;i<layers;++i) {
            S l=name+"layers."+std::to_string(i)+".", p=physical+"blk."+std::to_string(i)+".";
            fuse(l+"attention.wqkv.weight",p,false,false);
            bind(l+"attention.wo.weight",p+"attn_o");
            bind(l+"attention_norm.weight",p+"attn_norm");
            bind(l+"attention_layer_scale.gamma",p+"attn_scale");
            bind(l+"ffn_norm.weight",p+"ffn_norm");
            bind(l+"ffn_layer_scale.gamma",p+"ffn_scale");
            bind(l+"feed_forward.w1.weight",p+"ffn_gate");
            bind(l+"feed_forward.w2.weight",p+"ffn_down");
            bind(l+"feed_forward.w3.weight",p+"ffn_up");
        }
    };
    transformer(q+"pre_module.","codec.q.pre.",8);
    transformer(q+"post_module.","codec.q.post.",8);
    transformer(codec+"encoder.block.4.block.5.","codec.enc.blk.3.tf.",4);
    for (int i=-1;i<9;++i) {
        S idx=std::to_string(i);
        S l=q+(i<0?"semantic_quantizer.quantizers.0.":"quantizer.quantizers."+idx+".");
        S p=i<0?"codec.q.semantic.":"codec.q.residual."+idx+".";
        bind(l+"codebook.weight",p+"codebook");
        bind(l+"out_proj.weight",p+"out_proj.weight",{1024,8,1});
        bind(l+"in_proj.weight",p+"in_proj.weight",{8,1024,1});
        for (const S k: {"in_proj.bias","out_proj.bias"}) bind(l+k,p+k);
    }
    auto conv = [&](const S & l,const S & p,bool up=false) {
        bind(l+"bias",p+"bias");
        auto t=src(p+"weight");
        if (t.shape.size()==2) t.shape.insert(t.shape.begin(),1);
        check(t.shape.size()==3 && t.type==GGML_TYPE_F16);
        const auto k=t.shape[0], a=t.shape[1], b=t.shape[2];
        t.shape=up?Shape{b,a,k}:Shape{a,b,k};
        auto * dst=pack(t,t.byte_size);
        const auto * raw=bytes(src(p+"weight"));
        for (int64_t j=0;j<a;++j) for (int64_t n=0;n<b;++n) for (int64_t i=0;i<k;++i) {
            auto out=up?n*a+j:j*b+n;
            std::memcpy(dst+2*(out*k+i),raw+2*((i*a+j)*b+n),2);
        }
        store(t,l+"weight");
    };
    auto snake = [&](const S & l,const S & p) {
        const auto & t=src(p+"alpha");
        check(t.shape.size()==1);
        bind(l+"alpha",p+"alpha",{1,t.shape[0],1});
    };
    auto split_conv = [&](const S & l,const S & p,int channels,int stride,bool split) {
        bind(l+"bias",p+"bias");
        auto t=src(p+(split?"first":"weight"));
        check(t.type==GGML_TYPE_F16 && t.shape==Shape{split?2*channels:channels,channels*stride});
        const auto rows=t.shape[0];
        auto * dst=pack(t,t.byte_size*(split?2:1));
        t.shape={rows,channels,split?2*stride:stride};
        for (int part=0;part<(split?2:1);++part) {
            const auto & block=src(p+(split?(part?"second":"first"):"weight"));
            check(block.byte_size==t.byte_size && block.type==t.type);
            const auto * raw=bytes(block);
            for (int64_t j=0;j<rows;++j) for (int n=0;n<channels;++n) for (int i=0;i<stride;++i)
                std::memcpy(dst+2*((j*channels+n)*t.shape[2]+part*stride+i),raw+2*((j*stride+i)*channels+n),2);
        }
        store(t,l+"weight");
    };
    for (const bool encoder: {false,true}) {
        S l=codec+(encoder?"encoder.block.":"decoder.model."), p=encoder?"codec.enc.":"codec.dec.";
        conv(l+"0.conv.",p+"in_conv.");
        snake(l+"5.",p+"out_snake.");
        conv(l+"6.conv.",p+"out_conv.");
        for (int i=0;i<4;++i) {
            S a=l+std::to_string(i+1)+".block.", b=p+"blk."+std::to_string(i)+".";
            if (encoder) {
                snake(a+"3.",b+"snake.");
                const int rates[]={2,4,8,8};
                split_conv(a+"4.conv.",b+"down.",64<<i,rates[i],true);
            } else {
                snake(a+"0.",b+"snake.");
                conv(a+"1.conv.",b+"up.",true);
            }
            for (int j=0;j<3;++j) {
                S r=a+std::to_string(j+(encoder?0:2))+".block.", s=b+"res."+std::to_string(j)+".";
                snake(r+"0.",s+"snake1.");
                conv(r+"1.conv.",s+"conv1.");
                snake(r+"2.",s+"snake2.");
                conv(r+"3.conv.",s+"conv2.");
            }
        }
    }
    for (const bool up: {false,true}) for (int i=0;i<2;++i) {
        S l=q+(up?"upsample.":"downsample.")+std::to_string(i)+".";
        S p=S("codec.q.")+(up?"up.":"down.")+std::to_string(i)+".";
        if (up) conv(l+"0.conv.",p+"conv.",true);
        else split_conv(l+"0.conv.",p+"conv.",1024,2,false);
        l+="1.";
        p+="convnext.";
        bind(l+"gamma",p+"gamma");
        bind(l+"dwconv.conv.bias",p+"dwconv.bias");
        for (const S k: {"weight","bias"}) {
            bind(l+"norm."+k,p+"norm."+k);
            bind(l+"pwconv1."+k,p+"pw1."+k);
            bind(l+"pwconv2."+k,p+"pw2."+k);
        }
        auto t=src(p+"dwconv.weight");
        check(t.type==GGML_TYPE_F32 && t.shape==Shape{7,1024});
        t.shape={1024,1,7};
        auto * dst=pack(t,t.byte_size);
        const auto * raw=bytes(src(p+"dwconv.weight"));
        for (int n=0;n<1024;++n) for (int i=0;i<7;++i)
            std::memcpy(dst+4*(n*7+i),raw+4*(i*1024+n),4);
        store(t,l+"dwconv.conv.weight");
    }
}
