// Sürücü denetimi için küçük not uygulaması (Faz 19b). -DHATALI ile bilinen hatalar açılır:
//   I01 uzun not kaydedince yakalanmamış istisna     I02 "Eşitle" bellek hatası (SIGSEGV)
//   I03 "Rapor" ana iş parçacığını 15 sn dondurur    I04 parola sistem günlüğüne yazılır
//   I05 parola UserDefaults'a düz metin yazılır
#import <UIKit/UIKit.h>

static UIButton *dugme(NSString *kimlik, NSString *yazi, id hedef, SEL is) {
    UIButton *b = [UIButton buttonWithType:UIButtonTypeSystem];
    [b setTitle:yazi forState:UIControlStateNormal];
    b.accessibilityIdentifier = kimlik;
    [b addTarget:hedef action:is forControlEvents:UIControlEventTouchUpInside];
    return b;
}

@interface Form : UIViewController <UITextFieldDelegate>
@property(nonatomic, strong) UIStackView *yigin;
@property(nonatomic, strong) UILabel *durum;
@end

@implementation Form
- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = UIColor.systemBackgroundColor;
    self.yigin = [UIStackView new];
    self.yigin.axis = UILayoutConstraintAxisVertical;
    self.yigin.spacing = 16;
    self.yigin.translatesAutoresizingMaskIntoConstraints = NO;
    [self.view addSubview:self.yigin];
    UILayoutGuide *alan = self.view.safeAreaLayoutGuide;
    [NSLayoutConstraint activateConstraints:@[
        [self.yigin.topAnchor constraintEqualToAnchor:alan.topAnchor constant:16],
        [self.yigin.leadingAnchor constraintEqualToAnchor:alan.leadingAnchor constant:20],
        [self.yigin.trailingAnchor constraintEqualToAnchor:alan.trailingAnchor constant:-20],
    ]];
    self.durum = [UILabel new];
    self.durum.accessibilityIdentifier = @"durum";
    self.durum.text = @"Hazır";
    [self.yigin addArrangedSubview:self.durum];
}
- (UITextField *)alan:(NSString *)kimlik ipucu:(NSString *)ipucu {
    UITextField *t = [UITextField new];
    t.borderStyle = UITextBorderStyleRoundedRect;
    t.autocorrectionType = UITextAutocorrectionTypeNo;
    t.autocapitalizationType = UITextAutocapitalizationTypeNone;
    t.placeholder = ipucu;
    t.accessibilityIdentifier = kimlik;
    t.delegate = self;
    [self.yigin addArrangedSubview:t];
    return t;
}
- (BOOL)textFieldShouldReturn:(UITextField *)t { [t resignFirstResponder]; return YES; }
- (void)touchesBegan:(NSSet *)d withEvent:(UIEvent *)e { [self.view endEditing:YES]; }
@end

@interface NotEkrani : Form
@property(nonatomic, strong) UITextField *baslik;
@end
@implementation NotEkrani
- (void)viewDidLoad {
    [super viewDidLoad];
    self.title = @"Not";
    self.baslik = [self alan:@"notBasligi" ipucu:@"Not başlığı"];
    [self.yigin addArrangedSubview:dugme(@"notKaydet", @"Kaydet", self, @selector(kaydet))];
}
- (void)kaydet {
    NSString *metin = self.baslik.text;
#ifdef HATALI
    if (metin.length > 40) [@[] objectAtIndex:metin.length]; // I01
#endif
    self.durum.text = [NSString stringWithFormat:@"%lu harf kaydedildi", (unsigned long)metin.length];
}
@end

@interface HesapEkrani : Form
@property(nonatomic, strong) UITextField *eposta, *parola;
@end
@implementation HesapEkrani
- (void)viewDidLoad {
    [super viewDidLoad];
    self.title = @"Hesap";
    self.eposta = [self alan:@"eposta" ipucu:@"E-posta"];
    self.eposta.keyboardType = UIKeyboardTypeEmailAddress;
    self.parola = [self alan:@"parola" ipucu:@"Parola"];
    self.parola.secureTextEntry = YES;
    [self.yigin addArrangedSubview:dugme(@"girisYap", @"Giriş yap", self, @selector(giris))];
}
- (void)giris {
#ifdef HATALI
    NSLog(@"giriş: %@ / %@", self.eposta.text, self.parola.text);                                    // I04
    [NSUserDefaults.standardUserDefaults setObject:self.parola.text ?: @"" forKey:@"kayitliParola"]; // I05
#endif
    self.durum.text = @"Giriş yapıldı";
}
@end

@interface AyarEkrani : Form
@end
@implementation AyarEkrani
- (void)viewDidLoad {
    [super viewDidLoad];
    self.title = @"Ayarlar";
    UISwitch *s = [UISwitch new];
    s.accessibilityIdentifier = @"bildirim";
    [self.yigin addArrangedSubview:s];
    [self.yigin addArrangedSubview:dugme(@"esitle", @"Eşitle", self, @selector(esitle))];
    [self.yigin addArrangedSubview:dugme(@"rapor", @"Rapor", self, @selector(rapor))];
}
- (void)esitle {
#ifdef HATALI
    *(volatile int *)8 = 1; // I02
#endif
    self.durum.text = @"Eşitlendi";
}
- (void)rapor {
#ifdef HATALI
    [NSThread sleepForTimeInterval:15]; // I03
#endif
    self.durum.text = @"Rapor hazır";
}
@end

@interface AnaEkran : Form
@end
@implementation AnaEkran
- (void)viewDidLoad {
    [super viewDidLoad];
    self.title = @"Notlar";
    [self.yigin addArrangedSubview:dugme(@"yeniNot", @"Yeni not", self, @selector(yeni))];
    [self.yigin addArrangedSubview:dugme(@"hesap", @"Hesap", self, @selector(hesap))];
    [self.yigin addArrangedSubview:dugme(@"ayarlar", @"Ayarlar", self, @selector(ayarlar))];
}
- (void)yeni { [self.navigationController pushViewController:[NotEkrani new] animated:YES]; }
- (void)hesap { [self.navigationController pushViewController:[HesapEkrani new] animated:YES]; }
- (void)ayarlar { [self.navigationController pushViewController:[AyarEkrani new] animated:YES]; }
@end

@interface Uygulama : UIResponder <UIApplicationDelegate>
@property(nonatomic, strong) UIWindow *window;
@end
@implementation Uygulama
- (BOOL)application:(UIApplication *)app didFinishLaunchingWithOptions:(NSDictionary *)secenekler {
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.window.rootViewController = [[UINavigationController alloc] initWithRootViewController:[AnaEkran new]];
    [self.window makeKeyAndVisible];
    return YES;
}
- (BOOL)application:(UIApplication *)app openURL:(NSURL *)url options:(NSDictionary *)secenekler {
    [(UINavigationController *)self.window.rootViewController pushViewController:[NotEkrani new] animated:NO];
    return YES;
}
@end

int main(int argc, char *argv[]) {
    @autoreleasepool { return UIApplicationMain(argc, argv, nil, NSStringFromClass(Uygulama.class)); }
}
