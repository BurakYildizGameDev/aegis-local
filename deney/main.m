// Simülatör ölçümü için küçük uygulama: metin kutusu, düğme, liste, çökme ve donma.
#import <UIKit/UIKit.h>
@interface Ekran : UIViewController
@property(nonatomic, strong) UILabel *etiket;
@property(nonatomic, strong) UITextField *kutu;
@end
@implementation Ekran
- (void)viewDidLoad {
    [super viewDidLoad];
    self.view.backgroundColor = UIColor.systemBackgroundColor;
    UIStackView *yigin = [UIStackView new];
    yigin.axis = UILayoutConstraintAxisVertical;
    yigin.spacing = 8;
    yigin.frame = CGRectMake(20, 80, 340, 640);
    self.kutu = [UITextField new];
    self.kutu.borderStyle = UITextBorderStyleRoundedRect;
    self.kutu.placeholder = @"Not";
    self.kutu.accessibilityIdentifier = @"not";
    self.etiket = [UILabel new];
    self.etiket.text = @"bos";
    self.etiket.accessibilityIdentifier = @"etiket";
    [yigin addArrangedSubview:self.kutu];
    [yigin addArrangedSubview:self.etiket];
    for (NSString *ad in @[ @"kaydet", @"cokme", @"native", @"donma" ]) {
        UIButton *dugme = [UIButton buttonWithType:UIButtonTypeSystem];
        [dugme setTitle:ad forState:UIControlStateNormal];
        dugme.accessibilityIdentifier = ad;
        [dugme addTarget:self action:NSSelectorFromString(ad) forControlEvents:UIControlEventTouchUpInside];
        [yigin addArrangedSubview:dugme];
    }
    for (int i = 0; i < 12; i++) {
        UILabel *satir = [UILabel new];
        satir.text = [NSString stringWithFormat:@"satir %d", i];
        [yigin addArrangedSubview:satir];
    }
    [self.view addSubview:yigin];
}
- (void)kaydet { self.etiket.text = self.kutu.text; NSLog(@"kaydedildi %@", self.kutu.text); }
- (void)cokme { [@[] objectAtIndex:3]; }
- (void)native { *(volatile int *)8 = 1; }
- (void)donma { [NSThread sleepForTimeInterval:15]; }
@end
@interface Uygulama : UIResponder <UIApplicationDelegate>
@property(nonatomic, strong) UIWindow *window;
@end
@implementation Uygulama
- (BOOL)application:(UIApplication *)app didFinishLaunchingWithOptions:(NSDictionary *)options {
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.window.rootViewController = [Ekran new];
    [self.window makeKeyAndVisible];
    return YES;
}
@end
int main(int argc, char *argv[]) {
    @autoreleasepool { return UIApplicationMain(argc, argv, nil, NSStringFromClass(Uygulama.class)); }
}
