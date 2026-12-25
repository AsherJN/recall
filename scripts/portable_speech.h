/* Overwatch's text to speech (Options › Accessibility › Text to Speech; issue #97, REC-178). Windows
 * programs speak with the voices registered under HKLM\Software\Microsoft\Speech\Voices\Tokens. Wine
 * registers one without a name that can't speak, so the game's Voice menu offered only "Disabled".
 * The engine now speaks with the Mac's own voices (patches/wine-text-to-speech.patch), and brings the
 * program that knows them, recall-speech, beside its library.
 *
 * Each launch asks that program which voices to offer for the player's languages and registers them.
 * Overwatch lists every voice it finds, starts with the first one and seems to keep a player's choice
 * by its place in the list (December 22 check), so the program's order is kept: the tokens are
 * numbered, and Wine lists keys by name. What is registered is read back from environment/system.reg,
 * and the registry tool runs only when the list changed: the first launch, a voice downloaded or
 * removed, another language. An engine that can't speak gets none, so the game never offers a voice
 * that stays silent. */
static NSString *const speechVoicesKey=@"Software\\Microsoft\\Speech\\Voices";
static NSString *const speechTokenPrefix=@"RecallVoice";
// Wine's TTSEngineCom (dlls/msttsengine), which its setup registers.
static NSString *const speechEngineClass=@"{C64501F6-E6E6-451F-A150-25D0839BC510}";

static NSString *speechHelper(NSString *engine) {
    for(NSString *folder in @[@"lib/wine/aarch64-unix",@"lib/wine/x86_64-unix"]) {
        NSString *path=join(join(engine,folder),@"recall-speech");
        if([fm isExecutableFileAtPath:path])return path;
    }
    return nil;
}
// Battle.net's language when the player chose one (the game follows it), then the Mac's, in the player's order.
static NSArray *speechLanguages(void) {
    NSMutableArray *languages=[NSMutableArray array];
    NSString *chosen=@{@"koKR":@"ko-KR",@"zhCN":@"zh-CN"}[battleNetLanguage()];
    if(chosen)[languages addObject:chosen];
    if(koreanSupportChosen())[languages addObject:@"ko-KR"];
    [languages addObjectsFromArray:NSLocale.preferredLanguages];
    return languages;
}
/* The voices to offer, in order. None for an engine that can't speak; nil when its program gave no
 * usable answer, and what is registered then stays. The answer is one line of JSON, kept in
 * logs/speech-voices.log with whatever macOS's speech framework prints around it. */
static NSArray *speechVoices(NSString *engine) {
    NSString *helper=speechHelper(engine);
    if(!helper)return @[];
    if(waitTask(task(helper,[@[@"--voices"] arrayByAddingObjectsFromArray:speechLanguages()],nil,@"speech-voices.log"),15))return nil;
    NSString *log=[NSString stringWithContentsOfFile:join(join(root,@"logs"),@"speech-voices.log") encoding:NSUTF8StringEncoding error:nil];
    for(NSString *line in [log componentsSeparatedByString:@"\n"]) {
        if(![line hasPrefix:@"["])continue;
        NSArray *voices=[NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding] options:0 error:nil];
        if(![voices isKindOfClass:NSArray.class] || voices.count>99)continue;
        BOOL usable=YES;
        for(NSDictionary *voice in voices)
            usable&=[voice isKindOfClass:NSDictionary.class] && matches(voice[@"id"],@"^[A-Za-z0-9._ -]{1,200}$") &&
                matches(voice[@"language"],@"^[A-Za-z0-9-]{2,20}$") && matches(voice[@"lcid"],@"^[0-9a-f]{1,8}$") &&
                matches(voice[@"name"],@"^[^\\p{C}\\\\\"]{1,80}$") && matches(voice[@"gender"],@"^(Male|Female)?$");
        if(usable)return voices;
    }
    return nil;
}
// The registry keys for VOICES below ...\Voices\Tokens, each with its values; "" is a key's own value.
static NSDictionary *speechTokens(NSArray *voices) {
    NSMutableDictionary *keys=[NSMutableDictionary dictionary];
    [voices enumerateObjectsUsingBlock:^(NSDictionary *voice, NSUInteger i, BOOL *stop) {
        (void)stop;
        NSString *token=[NSString stringWithFormat:@"%@%02lu",speechTokenPrefix,(unsigned long)i+1];
        keys[token]=@{@"":voice[@"name"],@"CLSID":speechEngineClass,@"MacVoice":voice[@"id"],@"MacLanguage":voice[@"language"]};
        NSMutableDictionary *attributes=[@{@"Name":voice[@"name"],@"Language":voice[@"lcid"],@"Age":@"Adult",@"Vendor":@"Apple"} mutableCopy];
        if([voice[@"gender"] length])attributes[@"Gender"]=voice[@"gender"];
        keys[[token stringByAppendingString:@"\\Attributes"]]=attributes;
    }];
    return keys;
}
// A text as Wine writes it in its registry files (server/unicode.c, dump_strW): \\ and \", and \x with
// up to four hexadecimal digits for every character beyond ASCII. Nil for one it can't have written.
static NSString *registryText(NSString *written) {
    NSMutableString *text=[NSMutableString string];
    for(NSUInteger i=0;i<written.length;i++) {
        unichar c=[written characterAtIndex:i];
        if(c!='\\') {[text appendFormat:@"%C",c];continue;}
        if(++i>=written.length)return nil;
        c=[written characterAtIndex:i];
        if(c!='x') {[text appendFormat:@"%C",c];continue;}
        unsigned value=0;NSUInteger digits=0;
        while(digits<4 && i+1<written.length && isxdigit([written characterAtIndex:i+1])) {
            unichar d=[written characterAtIndex:++i];digits++;
            value=value*16+(unsigned)(d<='9' ? d-'0' : (d|0x20)-'a'+10);
        }
        if(!digits)return nil;
        [text appendFormat:@"%C",(unichar)value];
    }
    return text;
}
/* The same for the voices already registered. Nil when the file can't be read. It is Wine's registry
 * for the whole Windows environment, about 100,000 lines, so only these keys' lines are parsed. */
static NSDictionary *registeredSpeechTokens(void) {
    NSString *path=join(root,@"environment/system.reg");struct stat st;
    if(lstat(path.fileSystemRepresentation,&st) || !S_ISREG(st.st_mode))return nil;
    NSData *file=[NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:nil];
    if(!file)return nil;
    NSData *head=[[NSString stringWithFormat:@"\n[%@\\\\Tokens\\\\%@",[speechVoicesKey stringByReplacingOccurrencesOfString:@"\\" withString:@"\\\\"],speechTokenPrefix] dataUsingEncoding:NSASCIIStringEncoding];
    NSData *next=[@"\n[" dataUsingEncoding:NSASCIIStringEncoding];
    NSMutableDictionary *keys=[NSMutableDictionary dictionary];
    NSRange found=[file rangeOfData:head options:0 range:NSMakeRange(0,file.length)];
    while(found.location!=NSNotFound) {
        NSUInteger start=found.location+1;
        NSRange end=[file rangeOfData:next options:0 range:NSMakeRange(start,file.length-start)];
        NSUInteger stop=end.location==NSNotFound ? file.length : end.location;
        NSArray *lines=[[[NSString alloc] initWithData:[file subdataWithRange:NSMakeRange(start,stop-start)] encoding:NSUTF8StringEncoding] componentsSeparatedByString:@"\n"];
        NSRange close=[lines.firstObject rangeOfString:@"]" options:NSBackwardsSearch];
        NSString *name=close.location==NSNotFound ? nil : registryText([lines[0] substringWithRange:NSMakeRange(head.length-1-speechTokenPrefix.length,close.location-(head.length-1-speechTokenPrefix.length))]);
        NSMutableDictionary *values=[NSMutableDictionary dictionary];
        for(NSString *line in lines) {
            NSRange split=[line hasPrefix:@"@=\""] ? NSMakeRange(1,2) : [line hasPrefix:@"\""] ? [line rangeOfString:@"\"=\""] : NSMakeRange(NSNotFound,0);
            if(split.location==NSNotFound || ![line hasSuffix:@"\""] || line.length<=NSMaxRange(split))continue;
            NSString *value=registryText([line substringWithRange:NSMakeRange(NSMaxRange(split),line.length-1-NSMaxRange(split))]);
            NSString *label=[line hasPrefix:@"@"] ? @"" : [line substringWithRange:NSMakeRange(1,split.location-1)];
            if(value)values[label]=value;
        }
        if(name && values.count)keys[name]=values;
        found=[file rangeOfData:head options:0 range:NSMakeRange(stop,file.length-stop)];
    }
    return keys;
}
static NSString *registryQuoted(NSString *text) {
    return [NSString stringWithFormat:@"\"%@\"",[[text stringByReplacingOccurrencesOfString:@"\\" withString:@"\\\\"] stringByReplacingOccurrencesOfString:@"\"" withString:@"\\\""]];
}
// One import for Wine's registry tool: the voices registered before go, then KEYS, and the first voice
// becomes Windows' default one (programs that don't choose).
static NSString *speechRegistryFile(NSDictionary *registered, NSDictionary *keys) {
    NSString *voices=[@"HKEY_LOCAL_MACHINE\\" stringByAppendingString:speechVoicesKey],*tokens=[voices stringByAppendingString:@"\\Tokens\\"];
    NSMutableString *file=[NSMutableString stringWithString:@"Windows Registry Editor Version 5.00\r\n"];
    for(NSString *name in [registered.allKeys sortedArrayUsingSelector:@selector(compare:)])
        if(![name containsString:@"\\"])[file appendFormat:@"\r\n[-%@%@]\r\n",tokens,name];
    NSString *first=[NSString stringWithFormat:@"%@01",speechTokenPrefix];
    [file appendFormat:@"\r\n[%@]\r\n\"DefaultDefaultTokenId\"=%@\r\n",voices,keys[first] ? registryQuoted([tokens stringByAppendingString:first]) : @"-"];
    for(NSString *name in [keys.allKeys sortedArrayUsingSelector:@selector(compare:)]) {
        [file appendFormat:@"\r\n[%@%@]\r\n",tokens,name];
        for(NSString *value in [[keys[name] allKeys] sortedArrayUsingSelector:@selector(compare:)])
            [file appendFormat:@"%@=%@\r\n",value.length ? registryQuoted(value) : @"@",registryQuoted(keys[name][value])];
    }
    return file;
}
/* Registers the voices ENGINE offers, if they changed. Without APPLY it only reports whether they
 * would. Never fails: a launch goes on without them. Reports speech_voices. */
static BOOL configureSpeech(NSString *engine, BOOL apply) {
    NSArray *voices=speechVoices(engine);
    NSDictionary *registered=registeredSpeechTokens(),*keys=voices ? speechTokens(voices) : nil;
    BOOL differ=keys && registered && ![keys isEqual:registered],ok=YES;
    NSMutableDictionary *details=[@{@"changed":@((BOOL)(!apply && differ)),@"voices":[voices valueForKey:@"name"] ?: @[]} mutableCopy];
    if(!voices)details[@"unavailable"]=@YES;
    if(!registered)details[@"registry"]=@"unreadable";
    if(apply && differ) {
        // UTF-16 with its mark, as Windows' own files are: names can be in any language.
        NSMutableData *file=[NSMutableData dataWithBytes:"\xff\xfe" length:2];
        [file appendData:[speechRegistryFile(registered,keys) dataUsingEncoding:NSUTF16LittleEndianStringEncoding]];
        NSString *path=join(root,@"tmp/speech.reg");
        ok=[file writeToFile:path atomically:YES] &&
           registryTool(engine,@[@"import",[@"Z:" stringByAppendingString:[path stringByReplacingOccurrencesOfString:@"/" withString:@"\\"]]],@"speech.log");
        [fm removeItemAtPath:path error:nil];
        details[@"changed"]=@(ok);
        if(!ok)details[@"failed"]=@YES;
    }
    event(@"speech_voices",details);
    return ok;
}
