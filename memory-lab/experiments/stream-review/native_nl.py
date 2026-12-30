"""Reuse Memory Lab's local Apple NL entrypoint. The isolated node index can store embeddings locally."""
from pathlib import Path
import ctypes as c
import math
from functools import lru_cache
P,N=c.c_void_p,c.c_size_t
WORD=c.CFUNCTYPE(None,P,P,N,P,N)
VEC=c.CFUNCTYPE(None,P,c.POINTER(c.c_float),N)
@lru_cache(maxsize=1)
def local():
    fun=c.CDLL(str(Path(__file__).with_name('semantic.dylib'))).memory_natural_analyze
    fun.argtypes=[c.c_char_p,N,P,WORD,VEC,c.c_int,c.c_int]
    fun.restype=None
    return fun
def analyze(text, *, sentence=True):
    terms=[];vector=[]
    @WORD
    def word(_,p,n,latin,m):
        terms.append(c.string_at(p,n).decode().casefold())
    @VEC
    def vec(_,p,n):
        vector.extend(p[:n])
    data=text.encode()
    local()(data,len(data),None,word,vec,2,int(sentence))
    if not sentence:
        return terms
    norm=math.sqrt(sum(x*x for x in vector))
    if not terms or len(vector)!=640 or not math.isfinite(norm) or norm==0:
        raise ValueError('local Chinese model unavailable')
    return terms,[x/norm for x in vector]
def tokenize(text):
    return analyze(text,sentence=False)
def cosine(a,b):
    return sum(i*j for i,j in zip(a,b))
def word_vector(text):
    model=c.CDLL(str(Path(__file__).with_name('semantic.dylib')))
    if not model.memory_natural_has_word_model():raise ValueError('local word model unavailable')
    f=model.memory_natural_word_vector
    f.argtypes=[c.c_char_p,N,P,VEC]
    f.restype=None
    vector=[]
    @VEC
    def vec(_,p,n):
        vector.extend(p[:n])
    data=text.encode()
    f(data,len(data),None,vec)
    norm=math.sqrt(sum(x*x for x in vector))
    if norm and math.isfinite(norm):return [x/norm for x in vector]
    return []
