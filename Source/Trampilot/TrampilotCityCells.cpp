#include "TrampilotCityCells.h"
#if WITH_EDITOR
#include "Editor.h"
#include "LevelEditorViewport.h"
#endif

#include "Trampilot.h"
#include "TrampilotCars.h"

#include "Camera/PlayerCameraManager.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/StaticMesh.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Pawn.h"
#include "Kismet/GameplayStatics.h"
#include "Materials/MaterialInterface.h"
#include "MeshDescription.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "ProceduralMeshComponent.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "StaticMeshAttributes.h"

namespace
{
	constexpr int32 BlockCells = 4;              // a far ground mesh covers 4 x 4 cells
	constexpr double FineRange = 3000.0;         // far ground at 16 m within this distance of the track's box, 32 m beyond (m)
	constexpr int32 MaxLoading = 8;              // cells loading at a time
	constexpr int32 ShownPerTick = 2;            // cells that get their components in one tick (more in the first seconds)
	constexpr int32 BlocksPerTick = 2;           // far ground meshes rebuilt in one tick
	constexpr int32 NumTreeKinds = 12;           // as ATrampilotRoute::BuildRealStreet

	const TCHAR* TreeNames[NumTreeKinds] = { TEXT("SM_Tree_Broadleaf"), TEXT("SM_Tree_Conifer"), TEXT("SM_Tree_Plane"),
		TEXT("SM_Tree_Lime"), TEXT("SM_Tree_Columnar"), TEXT("SM_Tree_Birch"), TEXT("SM_Tree_Ornamental"),
		TEXT("SM_Tree_Maple"), TEXT("SM_Tree_Chestnut"), TEXT("SM_Tree_Hornbeam"),
		TEXT("SM_Tree_Robinia"), TEXT("SM_Tree_Oak") };

	uint32 CellHash(uint32 X)
	{
		X ^= X >> 16; X *= 0x7feb352dU;
		X ^= X >> 15; X *= 0x846ca68bU;
		X ^= X >> 16;
		return X;
	}

	FVector ToWorld(double East, double North, double Up)
	{
		return FVector(East * 100.0, -North * 100.0, Up * 100.0);
	}

	FSoftObjectPath AssetPath(const FString& PackagePath)
	{
		return PackagePath.IsEmpty() ? FSoftObjectPath() : FSoftObjectPath(PackagePath + TEXT(".") + FPaths::GetBaseFilename(PackagePath));
	}
}

UTrampilotCityCells::UTrampilotCityCells()
{
	PrimaryComponentTick.bCanEverTick = true;
	PrimaryComponentTick.bStartWithTickEnabled = true;
	PrimaryComponentTick.TickInterval = 0.1f;
	bTickInEditor = true;   // the editor shows the whole city too, streamed round the viewport's camera
}

int32 UTrampilotCityCells::Setup(const FString& ListPath, const TArray<FBox2D>& RouteGround, const FBox2D& RouteBox,
	USceneComponent* AttachTo, UMaterialInterface* FarMaterial, FName Tag)
{
	Parent = AttachTo;
	FarGroundMaterial = FarMaterial;
	GeneratedTag = Tag;
	DataDir = FPaths::GetPath(ListPath);

	FString Text;
	TSharedPtr<FJsonObject> Root;
	if (!FFileHelper::LoadFileToString(Text, *ListPath) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) || !Root.IsValid())
	{
		return 0;
	}
	const TArray<TSharedPtr<FJsonValue>>* List = nullptr;
	if (!Root->TryGetArrayField(TEXT("cells"), List))
	{
		return 0;
	}
	Root->TryGetNumberField(TEXT("cell_size"), CellSize);
	FString FarFile;
	if (Root->TryGetStringField(TEXT("far_file"), FarFile))
	{
		Root->TryGetNumberField(TEXT("far_points"), FarPoints);
		Root->TryGetNumberField(TEXT("far_bytes"), FarBytes);
		if (FarBytes != FarPoints * FarPoints * 5 || !FFileHelper::LoadFileToArray(FarData, *(DataDir / FarFile)))
		{
			FarData.Reset();
		}
	}

	int32 WithMeshes = 0, WithFar = 0, UnderRoute = 0;
	Cells.Reserve(List->Num());
	for (const TSharedPtr<FJsonValue>& Value : *List)
	{
		const TSharedPtr<FJsonObject>* Object = nullptr;
		const TArray<TSharedPtr<FJsonValue>>* Bounds = nullptr;
		if (!Value->TryGetObject(Object) || !(*Object)->TryGetArrayField(TEXT("bounds"), Bounds) || Bounds->Num() != 4)
		{
			continue;
		}
		FCell Cell;
		(*Object)->TryGetStringField(TEXT("id"), Cell.Id);
		Cell.Square = FBox2D(FVector2D((*Bounds)[0]->AsNumber(), (*Bounds)[1]->AsNumber()), FVector2D((*Bounds)[2]->AsNumber(), (*Bounds)[3]->AsNumber()));
		Cell.Index = FIntPoint(FMath::RoundToInt32(Cell.Square.Min.X / CellSize), FMath::RoundToInt32(Cell.Square.Min.Y / CellSize));
		FString Ground, Shells, Zone;
		(*Object)->TryGetStringField(TEXT("ground"), Ground);
		(*Object)->TryGetStringField(TEXT("buildings"), Shells);
		(*Object)->TryGetStringField(TEXT("zone"), Zone);
		Cell.Ground = AssetPath(Ground);
		Cell.Shells = AssetPath(Shells);
		Cell.bBelt = Zone == TEXT("belt");
		(*Object)->TryGetNumberField(TEXT("trees"), Cell.NumTrees);
		(*Object)->TryGetNumberField(TEXT("parked"), Cell.NumParked);
		(*Object)->TryGetNumberField(TEXT("lamps"), Cell.NumLamps);
		(*Object)->TryGetNumberField(TEXT("tram"), Cell.NumTram);
		(*Object)->TryGetNumberField(TEXT("far"), Cell.Far);
		if (Cell.Far < 0 || (Cell.Far + 1) * FarBytes > FarData.Num())
		{
			Cell.Far = INDEX_NONE;
		}
		// the quarters of the cell (the route build's ground tiles are half a cell wide) that lie under the route's ground
		const double Half = CellSize / 2.0;
		for (int32 Quarter = 0; Quarter < 4; ++Quarter)
		{
			const FVector2D Middle = Cell.Square.Min + FVector2D((Quarter % 2 + 0.5) * Half, (Quarter / 2 + 0.5) * Half);
			if (RouteGround.ContainsByPredicate([&Middle](const FBox2D& Tile) { return Tile.IsInside(Middle); }))
			{
				Cell.RouteQuarters |= uint8(1 << Quarter);
			}
		}
		UnderRoute += Cell.RouteQuarters == 15 ? 1 : 0;
		Cell.bFine = RouteBox.bIsValid && FMath::Sqrt(RouteBox.ComputeSquaredDistanceToPoint(Cell.Square.GetCenter())) < FineRange;
		if (Cell.Far != INDEX_NONE)
		{
			float Lowest = TNumericLimits<float>::Max();
			for (int32 Row = 0; Row < FarPoints; ++Row)
			{
				for (int32 Column = 0; Column < FarPoints; ++Column)
				{
					Lowest = FMath::Min(Lowest, FarHeight(Cell, Row, Column));
				}
			}
			Cell.MinZ = Lowest;
			++WithFar;
		}
		WithMeshes += Cell.Ground.IsValid() || Cell.Shells.IsValid() ? 1 : 0;
		const int32 Number = Cells.Add(MoveTemp(Cell));
		CellAt.Add(Cells[Number].Index, Number);
		const FIntPoint BlockIndex(FMath::FloorToInt32(double(Cells[Number].Index.X) / BlockCells), FMath::FloorToInt32(double(Cells[Number].Index.Y) / BlockCells));
		FBlock& Block = Blocks.FindOrAdd(BlockIndex);
		Block.Index = BlockIndex;
		Block.Cells.Add(Number);
	}

	// The far buildings: CellBuildings_<route>.far beside Cells_<route>.json (-NoFarCity leaves them out).
	if (!FParse::Param(FCommandLine::Get(), TEXT("NoFarCity")))
	{
		bFarBuildingShadows = FParse::Param(FCommandLine::Get(), TEXT("FarCityShadows"));
		ReadFarBuildings(DataDir / FPaths::GetBaseFilename(ListPath).Replace(TEXT("Cells_"), TEXT("CellBuildings_")) + TEXT(".far"));
	}

	// The tree meshes of the route's street (Tools/build-trees.py), with their large variants.
	if (AActor* Owner = GetOwner())
	{
		TreeComponents.SetNum(NumTreeKinds * 2);
		for (int32 Slot = 0; Slot < NumTreeKinds * 2; ++Slot)
		{
			const FString Name = FString(TreeNames[Slot / 2]) + (Slot % 2 ? TEXT("_L") : TEXT(""));
			UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Street/%s.%s"), *Name, *Name), nullptr, LOAD_NoWarn | LOAD_Quiet);
			if (!Mesh)
			{
				continue;
			}
			UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(Owner,
				MakeUniqueObjectName(Owner, UInstancedStaticMeshComponent::StaticClass(), *(TEXT("Cell") + Name)), RF_Transient);
			Instances->ComponentTags.Add(GeneratedTag);
			Instances->SetupAttachment(Parent);
			Instances->SetStaticMesh(Mesh);
			Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			Instances->bAffectDynamicIndirectLighting = false;      // as the route's trees: leaf cards stay out of Lumen's surface cache
			Instances->RegisterComponent();
			TreeComponents[Slot] = Instances;
		}
		// The parked cars (-NoParked leaves them out): the street's car models, painted per instance as the route's.
		FParse::Value(FCommandLine::Get(), TEXT("ParkedRadius="), ParkedRadius);     // m, for checks
		if (!FParse::Param(FCommandLine::Get(), TEXT("NoParked")))
		{
			CarComponents.SetNum(TrampilotCars::NumCarModels);
			for (int32 Model = 0; Model < TrampilotCars::NumCarModels; ++Model)
			{
				const FString Name = TrampilotCars::CarModels[Model];
				UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Street/%s.%s"), *Name, *Name), nullptr, LOAD_NoWarn | LOAD_Quiet);
				if (!Mesh)
				{
					continue;
				}
				UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(Owner,
					MakeUniqueObjectName(Owner, UInstancedStaticMeshComponent::StaticClass(), *(TEXT("CellParked") + Name)), RF_Transient);
				Instances->ComponentTags.Add(GeneratedTag);
				Instances->SetupAttachment(Parent);
				Instances->SetStaticMesh(Mesh);
				Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
				Instances->SetNumCustomDataFloats(TrampilotCars::NumFloats);
				// the cells near the camera only (ParkedRadius); beyond 400 m a car is a few pixels
				Instances->SetCullDistances(0, 40000);
				// parked: the wheels do not turn. Without this the rolling wheels' world position offset made every
				// parked car invalidate its virtual shadow map pages each frame.
				Instances->SetEvaluateWorldPositionOffset(false);
				Instances->SetCastShadow(!FParse::Param(FCommandLine::Get(), TEXT("NoParkedShadows")));
				// a parked car's headlights are off: its beam cones (additive, M_CarBeam) would still be drawn,
				// thousands of large translucent cones; the slot gets a material that draws nothing
				if (UMaterialInterface* Hidden = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/EngineMaterials/NaniteHiddenSectionMaterial.NaniteHiddenSectionMaterial")))
				{
					for (int32 Slot = 0; Slot < Mesh->GetStaticMaterials().Num(); ++Slot)
					{
						if (Mesh->GetStaticMaterials()[Slot].MaterialSlotName.ToString().StartsWith(TEXT("CarBeam")))
						{
							Instances->SetMaterial(Slot, Hidden);
						}
					}
				}
				Instances->RegisterComponent();
				CarComponents[Model] = Instances;
			}
		}
	}

	for (TPair<FIntPoint, FBlock>& Block : Blocks)
	{
		BuildBlock(Block.Value);
	}
	UE_LOG(LogTrampilot, Log, TEXT("City cells: %d known (%s), %d with meshes, far ground for %d in %d blocks, %d wholly under the route build's ground; loaded within %.0f m of the camera, kept to %.0f m"),
		Cells.Num(), *FPaths::GetCleanFilename(ListPath), WithMeshes, WithFar, Blocks.Num(), UnderRoute, LoadRadius, KeepRadius);
	return Cells.Num();
}

UTrampilotCityCells::FBlock* UTrampilotCityCells::BlockOf(const FCell& Cell)
{
	return Blocks.Find(FIntPoint(FMath::FloorToInt32(double(Cell.Index.X) / BlockCells), FMath::FloorToInt32(double(Cell.Index.Y) / BlockCells)));
}

void UTrampilotCityCells::ReadFarBuildings(const FString& Path)
{
	// "TPFB", version, cells, 0; per cell int16 ix, iy, uint32 offset, uint32 prisms; then the prisms (build_far.py)
	FarBuildingMaterial = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Materials/M_CellFar.M_CellFar"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	if (!FPaths::FileExists(Path) || !FFileHelper::LoadFileToArray(FarBuildingData, *Path))
	{
		return;
	}
	const uint8* Data = FarBuildingData.GetData();
	const int64 Size = FarBuildingData.Num();
	auto U32 = [Data](int64 At) { return uint32(Data[At]) | uint32(Data[At + 1]) << 8 | uint32(Data[At + 2]) << 16 | uint32(Data[At + 3]) << 24; };
	auto I16 = [Data](int64 At) { return int16(uint16(Data[At]) | uint16(Data[At + 1]) << 8); };
	if (!FarBuildingMaterial || Size < 16 || FMemory::Memcmp(Data, "TPFB", 4) != 0 || U32(4) != 1 || 16 + int64(U32(8)) * 12 > Size)
	{
		UE_LOG(LogTrampilot, Warning, TEXT("City cells: no far buildings (%s)"), FarBuildingMaterial ? *FString::Printf(TEXT("%s is not a far buildings file of version 1"), *Path)
			: TEXT("M_CellFar is missing: run Tools/import-cells.py -ListOnly"));
		FarBuildingData.Empty();
		return;
	}
	const int32 Listed = int32(U32(8));
	int32 WithBuildings = 0;
	int64 Prisms = 0;
	for (int32 Entry = 0; Entry < Listed; ++Entry)
	{
		const int64 At = 16 + int64(Entry) * 12;
		const int32* Number = CellAt.Find(FIntPoint(I16(At), I16(At + 2)));
		const int64 Offset = U32(At + 4);
		const int32 Count = int32(U32(At + 8));
		if (!Number || Count <= 0 || Offset >= Size)
		{
			continue;
		}
		FCell& Cell = Cells[*Number];
		Cell.FarBuildings = Offset;
		Cell.NumFarBuildings = Count;
		Prisms += Count;
		++WithBuildings;
		if (FBlock* Block = BlockOf(Cell))
		{
			FarBuildingBlocksPending += Block->bBuildingsPending ? 0 : 1;
			Block->bBuildingsPending = true;
		}
	}
	UE_LOG(LogTrampilot, Log, TEXT("City cells: far buildings of %d cells, %lld prisms, to be made in %d blocks (%s)"),
		WithBuildings, Prisms, FarBuildingBlocksPending, *FPaths::GetCleanFilename(Path));
}

void UTrampilotCityCells::BuildFarBuildings(FBlock& Block)
{
	Block.bBuildingsPending = false;
	--FarBuildingBlocksPending;
	AActor* Owner = GetOwner();
	if (!Owner || !FarBuildingMaterial)
	{
		return;
	}
	const uint8* Data = FarBuildingData.GetData();
	const int64 Size = FarBuildingData.Num();
	auto I16 = [Data](int64 At) { return int16(uint16(Data[At]) | uint16(Data[At + 1]) << 8); };

	// first how much there is, so nothing grows while the mesh is filled
	int32 NumPoints = 0, NumPrisms = 0;
	for (const int32 Number : Block.Cells)
	{
		const FCell& Cell = Cells[Number];
		int64 At = Cell.FarBuildings;
		for (int32 Prism = 0; Prism < Cell.NumFarBuildings && At >= 0 && At + 12 <= Size; ++Prism)
		{
			const int32 N = Data[At];
			if (N < 3 || At + 12 + N * 4 + (N - 2) * 3 > Size)
			{
				break;
			}
			NumPoints += N;
			++NumPrisms;
			At += 12 + N * 4 + (N - 2) * 3;
		}
	}
	if (NumPrisms == 0)
	{
		return;
	}
	FMeshDescription Description;
	FStaticMeshAttributes Attributes(Description);
	Attributes.Register();
	Description.ReserveNewVertices(NumPoints * 2);
	Description.ReserveNewVertexInstances(NumPoints * 5);
	Description.ReserveNewTriangles(NumPoints * 3);
	Description.ReserveNewPolygons(NumPoints * 3);
	Description.ReserveNewEdges(NumPoints * 5);
	const FName SlotName(TEXT("Far"));
	const FPolygonGroupID Group = Description.CreatePolygonGroup();
	Attributes.GetPolygonGroupMaterialSlotNames()[Group] = SlotName;
	TVertexAttributesRef<FVector3f> Positions = Attributes.GetVertexPositions();
	TVertexInstanceAttributesRef<FVector3f> Normals = Attributes.GetVertexInstanceNormals();
	TVertexInstanceAttributesRef<FVector3f> Tangents = Attributes.GetVertexInstanceTangents();
	TVertexInstanceAttributesRef<float> Signs = Attributes.GetVertexInstanceBinormalSigns();
	TVertexInstanceAttributesRef<FVector4f> Colours = Attributes.GetVertexInstanceColors();

	auto Corner = [&](FVertexID Vertex, const FVector3f& Normal, const FVector3f& Tangent, const FVector4f& Colour)
	{
		const FVertexInstanceID Instance = Description.CreateVertexInstance(Vertex);
		Normals[Instance] = Normal;
		Tangents[Instance] = Tangent;
		Signs[Instance] = 1.0f;
		Colours[Instance] = Colour;
		return Instance;
	};
	TArray<FVertexID> Top, Foot;
	TArray<FVertexInstanceID> Lid;
	TArray<FVector2D> Points;
	int32 NumTriangles = 0;
	for (const int32 Number : Block.Cells)
	{
		const FCell& Cell = Cells[Number];
		// which of the block's 16 cells: the material folds a cell's prisms away by this number (in the colour's alpha)
		const int32 Slot = (Cell.Index.X - Block.Index.X * BlockCells) + BlockCells * (Cell.Index.Y - Block.Index.Y * BlockCells);
		const float Alpha = float(Slot) / 15.0f;
		int64 At = Cell.FarBuildings;
		for (int32 Prism = 0; Prism < Cell.NumFarBuildings && At >= 0 && At + 12 <= Size; ++Prism)
		{
			const int32 N = Data[At];
			if (N < 3 || At + 12 + N * 4 + (N - 2) * 3 > Size)
			{
				break;
			}
			const uint8 Flags = Data[At + 1];
			const double FootZ = I16(At + 2) * 0.1, TopZ = I16(At + 4) * 0.1;
			// the vertex colour is stored as sRGB bytes again (the material undoes that, as M_CellRoof does)
			FVector4f Wall(FLinearColor::FromSRGBColor(FColor(Data[At + 6], Data[At + 7], Data[At + 8])));
			FVector4f Roof(FLinearColor::FromSRGBColor(FColor(Data[At + 9], Data[At + 10], Data[At + 11])));
			Wall.W = Roof.W = Alpha;
			// Down in the streets less of the sky is seen: the walls darken towards the ground (not on a prism that
			// stands on another, nor under a canopy).
			FVector4f WallLow = Wall;
			if (!(Flags & 3))
			{
				WallLow.X *= 0.45f; WallLow.Y *= 0.45f; WallLow.Z *= 0.45f;
			}
			At += 12;
			Top.Reset(N); Foot.Reset(N); Lid.Reset(N); Points.Reset(N);
			for (int32 Point = 0; Point < N; ++Point)
			{
				const FVector2D P(Cell.Square.Min.X + I16(At + Point * 4) * 0.1, Cell.Square.Min.Y + I16(At + Point * 4 + 2) * 0.1);
				Points.Add(P);
				const FVertexID High = Description.CreateVertex(), Low = Description.CreateVertex();
				Positions[High] = FVector3f(ToWorld(P.X, P.Y, TopZ));
				Positions[Low] = FVector3f(ToWorld(P.X, P.Y, FootZ));
				Top.Add(High);
				Foot.Add(Low);
				Lid.Add(Corner(High, FVector3f::UpVector, FVector3f::ForwardVector, Roof));
			}
			At += N * 4;
			// the top, as the file cut it into triangles (anticlockwise seen from above, x east, y north)
			for (int32 Triangle = 0; Triangle < N - 2; ++Triangle, At += 3)
			{
				const int32 A = Data[At], B = Data[At + 1], C = Data[At + 2];
				if (A < N && B < N && C < N && A != B && B != C && A != C)
				{
					Description.CreateTriangle(Group, { Lid[A], Lid[B], Lid[C] });
					++NumTriangles;
				}
			}
			// the walls, each with its own corners so every wall is lit as a flat face
			for (int32 Point = 0; Point < N; ++Point)
			{
				const int32 Next = (Point + 1) % N;
				const FVector2D Along = Points[Next] - Points[Point];
				const double Length = Along.Size();
				if (Length < 0.01)
				{
					continue;
				}
				const FVector3f Normal(float(Along.Y / Length), float(Along.X / Length), 0.0f);        // outwards; world y runs south
				const FVector3f Tangent(float(Along.X / Length), float(-Along.Y / Length), 0.0f);
				const FVertexInstanceID LowA = Corner(Foot[Point], Normal, Tangent, WallLow), LowB = Corner(Foot[Next], Normal, Tangent, WallLow);
				const FVertexInstanceID HighA = Corner(Top[Point], Normal, Tangent, Wall), HighB = Corner(Top[Next], Normal, Tangent, Wall);
				Description.CreateTriangle(Group, { LowA, LowB, HighB });
				Description.CreateTriangle(Group, { LowA, HighB, HighA });
				NumTriangles += 2;
			}
		}
	}

	UStaticMesh* Mesh = NewObject<UStaticMesh>(Owner, MakeUniqueObjectName(Owner, UStaticMesh::StaticClass(), TEXT("FarBuildings")), RF_Transient);
	FStaticMaterial Material(FarBuildingMaterial, SlotName, SlotName);
	Material.UVChannelData = FMeshUVChannelInfo(1.0f);
	Mesh->GetStaticMaterials().Add(Material);
	Mesh->bSupportRayTracing = false;
	UStaticMesh::FBuildMeshDescriptionsParams Params;
	Params.bFastBuild = true;                 // straight to the render buffers: no derived data, no collision
	Params.bCommitMeshDescription = false;
	Params.bMarkPackageDirty = false;
	Params.bBuildSimpleCollision = false;
	if (!Mesh->BuildFromMeshDescriptions({ &Description }, Params))
	{
		return;
	}
	UStaticMeshComponent* Component = NewObject<UStaticMeshComponent>(Owner, MakeUniqueObjectName(Owner, UStaticMeshComponent::StaticClass(), TEXT("FarBuildings")), RF_Transient);
	Component->ComponentTags.Add(GeneratedTag);
	Component->SetupAttachment(Parent);
	Component->SetMobility(EComponentMobility::Static);
	Component->SetStaticMesh(Mesh);
	Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	Component->SetCastShadow(bFarBuildingShadows);
	Component->bAffectDynamicIndirectLighting = false;
	Component->bAffectDistanceFieldLighting = false;
	Component->SetCustomPrimitiveDataFloat(0, float(Block.HiddenCells));
	Component->RegisterComponent();
	Block.Buildings = Component;
	++FarBuildingBlocks;
	FarBuildingTriangles += NumTriangles;
	FarBuildingVertices += Description.VertexInstances().Num();
}

void UTrampilotCityCells::SetFarBuildingsHidden(const FCell& Cell, bool bHidden)
{
	FBlock* Block = Cell.NumFarBuildings > 0 ? BlockOf(Cell) : nullptr;
	if (!Block)
	{
		return;
	}
	const uint32 Bit = 1u << ((Cell.Index.X - Block->Index.X * BlockCells) + BlockCells * (Cell.Index.Y - Block->Index.Y * BlockCells));
	const uint32 Hidden = bHidden ? Block->HiddenCells | Bit : Block->HiddenCells & ~Bit;
	if (Hidden != Block->HiddenCells)
	{
		Block->HiddenCells = Hidden;
		if (UStaticMeshComponent* Component = Block->Buildings.Get())
		{
			Component->SetCustomPrimitiveDataFloat(0, float(Hidden));      // 16 bits: exact in a float
		}
	}
}

float UTrampilotCityCells::FarHeight(const FCell& Cell, int32 Row, int32 Column) const
{
	const uint8* At = FarData.GetData() + int64(Cell.Far) * FarBytes + (Row * FarPoints + Column) * 2;
	return float(int16(uint16(At[0]) | uint16(At[1]) << 8)) * 0.1f;      // little-endian decimetres
}

bool UTrampilotCityCells::FarHeightAround(const FCell& Cell, int32 Row, int32 Column, float& Out) const
{
	const int32 Last = FarPoints - 1;
	const FIntPoint Step(Column < 0 ? -1 : Column > Last ? 1 : 0, Row < 0 ? -1 : Row > Last ? 1 : 0);
	if (Step == FIntPoint::ZeroValue)
	{
		Out = FarHeight(Cell, Row, Column);
		return true;
	}
	const int32* Number = CellAt.Find(Cell.Index + Step);
	if (!Number || Cells[*Number].Far == INDEX_NONE)
	{
		return false;
	}
	Out = FarHeight(Cells[*Number], Row - Step.Y * Last, Column - Step.X * Last);
	return true;
}

FVector3f UTrampilotCityCells::FarCover(const FCell& Cell, int32 Row, int32 Column) const
{
	// A point on the edge of a cell belongs to two cells (four at a corner), and each knows the cover on its own
	// side only: the mean of them, so the colour does not jump along the cell edges.
	const int32 Last = FarPoints - 1;
	FVector3f Sum = FVector3f::ZeroVector;
	int32 Count = 0;
	for (int32 DY = Row == 0 ? -1 : 0; DY <= (Row == Last ? 1 : 0); ++DY)
	{
		for (int32 DX = Column == 0 ? -1 : 0; DX <= (Column == Last ? 1 : 0); ++DX)
		{
			const FCell* Other = &Cell;
			if (DX || DY)
			{
				const int32* Number = CellAt.Find(Cell.Index + FIntPoint(DX, DY));
				Other = Number ? &Cells[*Number] : nullptr;
			}
			if (!Other || Other->Far == INDEX_NONE || Other->bBelt)
			{
				continue;
			}
			const uint8* At = FarData.GetData() + int64(Other->Far) * FarBytes + FarPoints * FarPoints * 2 + ((Row - DY * Last) * FarPoints + Column - DX * Last) * 3;
			Sum += FVector3f(At[0], At[1], At[2]);
			++Count;
		}
	}
	return Count ? Sum / (255.0f * Count) : FVector3f::ZeroVector;
}

bool UTrampilotCityCells::LowestGround(double X, double Y, double Reach, double& OutZ) const
{
	bool bFound = false;
	const int32 X0 = FMath::FloorToInt32((X - Reach) / CellSize), X1 = FMath::FloorToInt32((X + Reach) / CellSize);
	const int32 Y0 = FMath::FloorToInt32((Y - Reach) / CellSize), Y1 = FMath::FloorToInt32((Y + Reach) / CellSize);
	for (int32 IY = Y0; IY <= Y1; ++IY)
	{
		for (int32 IX = X0; IX <= X1; ++IX)
		{
			const int32* Number = CellAt.Find(FIntPoint(IX, IY));
			if (Number && Cells[*Number].Far != INDEX_NONE)
			{
				OutZ = bFound ? FMath::Min(OutZ, double(Cells[*Number].MinZ)) : double(Cells[*Number].MinZ);
				bFound = true;
			}
		}
	}
	return bFound;
}

void UTrampilotCityCells::BuildBlock(FBlock& Block)
{
	Block.bDirty = false;
	AActor* Owner = GetOwner();
	if (!Owner || FarData.Num() == 0)
	{
		return;
	}
	// What the land looks like from far away, by the land survey's cover (linear colours; M_Hinterland shows the
	// vertex colour where it has no orthophoto). Tuned against the loaded cells seen from above: "built" is all
	// the survey does not name, roofs and yards together.
	const FLinearColor Built(0.19f, 0.165f, 0.14f), Road(0.15f, 0.15f, 0.155f), Paved(0.28f, 0.27f, 0.25f);
	const FLinearColor Green(0.075f, 0.15f, 0.04f), Water(0.02f, 0.06f, 0.045f);
	TArray<FVector> Vertices;
	TArray<int32> Triangles;
	TArray<FVector> Normals;
	TArray<FLinearColor> Colours;
	for (const int32 Number : Block.Cells)
	{
		const FCell& Cell = Cells[Number];
		// a shown cell has its own ground (one without a ground mesh lies under the route's ground, or is not imported)
		if (Cell.Far == INDEX_NONE || Cell.RouteQuarters == 15 || Cell.bGroundShown)
		{
			continue;
		}
		const int32 Every = Cell.bFine ? 1 : 2;
		const int32 Points = (FarPoints - 1) / Every + 1;
		const double Step = CellSize / (FarPoints - 1);
		const int32 Base = Vertices.Num();
		for (int32 R = 0; R < Points; ++R)
		{
			for (int32 C = 0; C < Points; ++C)
			{
				const int32 Row = R * Every, Column = C * Every;
				const double Z = FarHeight(Cell, Row, Column);
				Vertices.Add(ToWorld(Cell.Square.Min.X + Column * Step, Cell.Square.Min.Y + Row * Step, Z));
				// the slope from the points on both sides, those of the neighbouring cell on an edge (so the light does not
				// change along the cell edges)
				float West = float(Z), East = float(Z), South = float(Z), North = float(Z);
				const int32 Left = FarHeightAround(Cell, Row, Column - Every, West) ? Every : 0;
				const int32 Right = FarHeightAround(Cell, Row, Column + Every, East) ? Every : 0;
				const int32 Down = FarHeightAround(Cell, Row - Every, Column, South) ? Every : 0;
				const int32 Up = FarHeightAround(Cell, Row + Every, Column, North) ? Every : 0;
				const double SlopeEast = Left + Right ? (East - West) / ((Left + Right) * Step) : 0.0;
				const double SlopeNorth = Down + Up ? (North - South) / ((Down + Up) * Step) : 0.0;
				Normals.Add(FVector(-SlopeEast, SlopeNorth, 1.0).GetSafeNormal());      // world y runs south
				if (Cell.bBelt)
				{
					// no land survey out there: the outer districts' roofs and gardens low down, woods on the slopes (as the land ring)
					const double Rise = FMath::Clamp((Z - 5.0) / 60.0, 0.0, 1.0);
					Colours.Add(FLinearColor::LerpUsingHSV(FLinearColor(0.14f, 0.16f, 0.085f), FLinearColor(0.04f, 0.085f, 0.03f), float(Rise)));
				}
				else
				{
					const FVector3f At = FarCover(Cell, Row, Column);
					const float Wet = FMath::Min3(At.X, At.Y, At.Z);
					const float OnRoad = At.X - Wet, OnPaved = At.Y - Wet, OnGreen = At.Z - Wet;
					const float Other = FMath::Max(0.0f, 1.0f - Wet - OnRoad - OnPaved - OnGreen);
					Colours.Add(Built * Other + Road * OnRoad + Paved * OnPaved + Green * OnGreen + Water * Wet);
				}
			}
		}
		for (int32 R = 0; R + 1 < Points; ++R)
		{
			for (int32 C = 0; C + 1 < Points; ++C)
			{
				// not where the route build has its own ground
				const int32 Quarter = (C * 2 >= Points - 1 ? 1 : 0) + (R * 2 >= Points - 1 ? 2 : 0);
				if (Cell.RouteQuarters & (1 << Quarter))
				{
					continue;
				}
				const int32 A = Base + R * Points + C, East = A + 1, North = A + Points, Across = North + 1;
				Triangles.Append({ A, Across, North, A, East, Across });      // facing up (world y runs south)
			}
		}
	}
	UProceduralMeshComponent* Mesh = Block.Mesh.Get();
	if (Triangles.Num() == 0)
	{
		if (Mesh)
		{
			Mesh->ClearAllMeshSections();
		}
		return;
	}
	if (!Mesh)
	{
		Mesh = NewObject<UProceduralMeshComponent>(Owner, MakeUniqueObjectName(Owner, UProceduralMeshComponent::StaticClass(), TEXT("FarGround")), RF_Transient);
		Mesh->ComponentTags.Add(GeneratedTag);
		Mesh->SetupAttachment(Parent);
		Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Mesh->SetCastShadow(false);
		Mesh->bAffectDynamicIndirectLighting = false;
		Mesh->RegisterComponent();
		Block.Mesh = Mesh;
	}
	Mesh->CreateMeshSection_LinearColor(0, Vertices, Triangles, Normals, TArray<FVector2D>(), Colours, TArray<FProcMeshTangent>(), false, false);
	if (FarGroundMaterial)
	{
		Mesh->SetMaterial(0, FarGroundMaterial);
	}
}

bool UTrampilotCityCells::ViewPoint(FVector2D& OutCamera, FVector2D& OutPawn) const
{
	const AActor* Owner = GetOwner();
#if WITH_EDITOR
	// In the editor (not playing) the cells follow the level viewport's camera: opening the project shows the city
	// round wherever one looks, as in the game
	const UWorld* World = GetWorld();
	if (Owner && World && World->WorldType == EWorldType::Editor && GEditor)
	{
		const FEditorViewportClient* Client = GCurrentLevelEditingViewportClient;
		if (!Client && GEditor->GetLevelViewportClients().Num() > 0)
		{
			Client = GEditor->GetLevelViewportClients()[0];
		}
		if (!Client)
		{
			return false;
		}
		const FVector Local = Owner->GetActorTransform().InverseTransformPosition(Client->GetViewLocation());
		OutCamera = OutPawn = FVector2D(Local.X / 100.0, -Local.Y / 100.0);
		return true;
	}
#endif
	const APlayerCameraManager* Camera = UGameplayStatics::GetPlayerCameraManager(this, 0);
	if (!Owner || !Camera)
	{
		return false;
	}
	const FTransform& Frame = Owner->GetActorTransform();
	const FVector Local = Frame.InverseTransformPosition(Camera->GetCameraLocation());
	OutCamera = OutPawn = FVector2D(Local.X / 100.0, -Local.Y / 100.0);
	if (const APawn* Pawn = UGameplayStatics::GetPlayerPawn(this, 0))
	{
		const FVector At = Frame.InverseTransformPosition(Pawn->GetActorLocation());
		OutPawn = FVector2D(At.X / 100.0, -At.Y / 100.0);
	}
	return true;
}

void UTrampilotCityCells::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	const UWorld* World = GetWorld();
	FVector2D Camera, Pawn;
	if (!World || !(World->IsGameWorld() || World->WorldType == EWorldType::Editor) || !ViewPoint(Camera, Pawn))
	{
		return;
	}
	const double Now = World->IsGameWorld() ? World->GetTimeSeconds() : FPlatformTime::Seconds();
	if (StartSeconds < 0.0)
	{
		StartSeconds = Now;
	}
	// The parked cars of the shown cells come and go with the distance (ParkedRadius).
	for (FCell& Cell : Cells)
	{
		if (Cell.State != ECellState::Shown || Cell.ParkedTransforms.Num() == 0)
		{
			continue;
		}
		const double Near = FMath::Sqrt(FMath::Min(Cell.Square.ComputeSquaredDistanceToPoint(Camera), Cell.Square.ComputeSquaredDistanceToPoint(Pawn)));
		if (Cell.Parked.Num() == 0 && Near < ParkedRadius)
		{
			ShowParked(Cell);
		}
		else if (Cell.Parked.Num() > 0 && Near > ParkedRadius + 100.0)
		{
			ShownParked -= Cell.Parked.Num();
			RemoveInstances(Cell.Parked, CarComponents);
		}
	}
	// Nothing to do while everything in reach is shown and neither the camera nor the tram has moved 8 m.
	if (bSettled && FVector2D::DistSquared(Camera, SettledCamera) < 64.0 && FVector2D::DistSquared(Pawn, SettledPawn) < 64.0)
	{
		return;
	}
	// A cell counts as near when it is near the camera or near the tram (the camera can be put far from it).
	auto Distance = [&Camera, &Pawn](const FCell& Cell)
	{
		return FMath::Sqrt(FMath::Min(Cell.Square.ComputeSquaredDistanceToPoint(Camera), Cell.Square.ComputeSquaredDistanceToPoint(Pawn)));
	};
	const double Keep = FMath::Max(KeepRadius, LoadRadius);
	TArray<TPair<double, int32>> Wanted;
	int32 Loading = 0;
	for (int32 Number = 0; Number < Cells.Num(); ++Number)
	{
		FCell& Cell = Cells[Number];
		if (!Cell.Loadable())
		{
			continue;
		}
		const double Far = Distance(Cell);
		if (Cell.State == ECellState::Idle)
		{
			if (Far < LoadRadius)
			{
				Wanted.Emplace(Far, Number);
			}
		}
		else if (Far > Keep)
		{
			Hide(Cell);
		}
		else if (Cell.State == ECellState::Loading)
		{
			++Loading;
		}
	}
	Wanted.Sort();
	for (const TPair<double, int32>& Next : Wanted)
	{
		if (Loading >= MaxLoading)
		{
			break;
		}
		FCell& Cell = Cells[Next.Value];
		TArray<FSoftObjectPath> Paths;
		if (Cell.Ground.IsValid())
		{
			Paths.Add(Cell.Ground);
		}
		if (Cell.Shells.IsValid())
		{
			Paths.Add(Cell.Shells);
		}
		Cell.Handle = Paths.Num() ? Streamable.RequestAsyncLoad(MoveTemp(Paths)) : nullptr;
		Cell.State = ECellState::Loading;
		++Loading;
	}
	// The cells whose meshes have arrived get their components, the nearest first; a few a tick, so that
	// driving into new cells does not show as a jolt (at the start all at once).
	TArray<TPair<double, int32>> Arrived;
	for (int32 Number = 0; Number < Cells.Num(); ++Number)
	{
		const FCell& Cell = Cells[Number];
		if (Cell.State == ECellState::Loading && (!Cell.Handle.IsValid() || Cell.Handle->HasLoadCompleted() || Cell.Handle->WasCanceled()))
		{
			Arrived.Emplace(Distance(Cell), Number);
		}
	}
	Arrived.Sort();
	const int32 Budget = Now - StartSeconds < 6.0 ? 24 : ShownPerTick;
	for (int32 Index = 0; Index < Arrived.Num() && Index < Budget; ++Index)
	{
		Show(Cells[Arrived[Index].Value]);
	}
	LoadingCells = Loading;

	int32 Rebuilt = 0;
	for (TPair<FIntPoint, FBlock>& Block : Blocks)
	{
		if (Block.Value.bDirty)
		{
			BuildBlock(Block.Value);
			if (++Rebuilt >= (Now - StartSeconds < 6.0 ? 64 : BlocksPerTick))
			{
				break;
			}
		}
	}
	// The far buildings, the blocks nearest the camera first: all within the first seconds (a block is some
	// thousand triangles and takes a few milliseconds).
	if (FarBuildingBlocksPending > 0)
	{
		TArray<TPair<double, FBlock*>> Pending;
		for (TPair<FIntPoint, FBlock>& Block : Blocks)
		{
			if (Block.Value.bBuildingsPending)
			{
				const FVector2D Middle = (FVector2D(Block.Key) + FVector2D(0.5, 0.5)) * BlockCells * CellSize;
				Pending.Emplace(FVector2D::DistSquared(Middle, Camera), &Block.Value);
			}
		}
		Pending.Sort([](const TPair<double, FBlock*>& A, const TPair<double, FBlock*>& B) { return A.Key < B.Key; });
		const double Began = FPlatformTime::Seconds();
		const double TimeBudget = Now - StartSeconds < 6.0 ? 0.25 : 0.02;
		for (const TPair<double, FBlock*>& Next : Pending)
		{
			BuildFarBuildings(*Next.Value);
			if (FPlatformTime::Seconds() - Began > TimeBudget)
			{
				break;
			}
		}
		FarBuildingSeconds += FPlatformTime::Seconds() - Began;
		if (FarBuildingBlocksPending <= 0)
		{
			FarBuildingData.Empty();
			UE_LOG(LogTrampilot, Log, TEXT("City cells: far buildings shown, %d blocks, %lld triangles, %lld vertices, made in %.2f s over the first %.1f s"),
				FarBuildingBlocks, FarBuildingTriangles, FarBuildingVertices, FarBuildingSeconds, Now - StartSeconds);
		}
	}
	bSettled = Wanted.Num() == 0 && Loading == 0 && Arrived.Num() == 0 && Rebuilt == 0 && FarBuildingBlocksPending <= 0;
	SettledCamera = Camera;
	SettledPawn = Pawn;
	if ((Now >= NextLogSeconds || bSettled) && ShownCells != LoggedShown && Arrived.Num() <= Budget)
	{
		LoggedShown = ShownCells;
		NextLogSeconds = Now + 5.0;
		UE_LOG(LogTrampilot, Log, TEXT("City cells: %d shown with %d trees and %d parked cars, %d loading (camera at %.0f, %.0f)"), ShownCells, ShownTrees, ShownParked, LoadingCells, Camera.X, Camera.Y);
	}
}

void UTrampilotCityCells::Show(FCell& Cell)
{
	AActor* Owner = GetOwner();
	if (!Owner)
	{
		return;
	}
	for (const FSoftObjectPath& Path : { Cell.Ground, Cell.Shells })
	{
		UStaticMesh* StaticMesh = Path.IsValid() ? Cast<UStaticMesh>(Path.ResolveObject()) : nullptr;
		if (!StaticMesh)
		{
			continue;
		}
		// The vertices are in the route's frame, like the route's own city meshes: at the actor's transform.
		UStaticMeshComponent* Component = NewObject<UStaticMeshComponent>(Owner, MakeUniqueObjectName(Owner, UStaticMeshComponent::StaticClass(), StaticMesh->GetFName()), RF_Transient);
		Component->ComponentTags.Add(GeneratedTag);
		Component->SetupAttachment(Parent);
		Component->SetMobility(EComponentMobility::Static);
		Component->SetStaticMesh(StaticMesh);
		Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Component->RegisterComponent();
		Cell.Meshes.Add(Component);
		Cell.bGroundShown |= Path == Cell.Ground;
		Cell.bShellsShown |= Path == Cell.Shells;
	}
	if (Cell.bShellsShown)
	{
		SetFarBuildingsHidden(Cell, true);
	}
	AddTrees(Cell);
	Cell.State = ECellState::Shown;
	++ShownCells;
	if (Cell.bGroundShown)
	{
		if (FBlock* Block = Blocks.Find(FIntPoint(FMath::FloorToInt32(double(Cell.Index.X) / BlockCells), FMath::FloorToInt32(double(Cell.Index.Y) / BlockCells))))
		{
			Block->bDirty = true;
		}
	}
}

void UTrampilotCityCells::Hide(FCell& Cell)
{
	for (const TWeakObjectPtr<UStaticMeshComponent>& Mesh : Cell.Meshes)
	{
		if (Mesh.IsValid())
		{
			Mesh->DestroyComponent();
		}
	}
	Cell.Meshes.Reset();
	const bool bHadGround = Cell.bGroundShown;
	Cell.bGroundShown = false;
	if (Cell.bShellsShown)
	{
		Cell.bShellsShown = false;
		SetFarBuildingsHidden(Cell, false);
	}
	// the cell's trees and cars leave the shared components
	ShownTrees -= Cell.Trees.Num();
	ShownParked -= Cell.Parked.Num();
	RemoveInstances(Cell.Trees, TreeComponents);
	RemoveInstances(Cell.Parked, CarComponents);
	Cell.ParkedTransforms.Reset();
	Cell.ParkedFloats.Reset();
	RemoveInstances(Cell.Lamps, LampComponents);
	Cell.LampLights.Reset();
	Release(Cell);
	if (Cell.State == ECellState::Shown)
	{
		--ShownCells;
	}
	if (bHadGround)
	{
		if (FBlock* Block = Blocks.Find(FIntPoint(FMath::FloorToInt32(double(Cell.Index.X) / BlockCells), FMath::FloorToInt32(double(Cell.Index.Y) / BlockCells))))
		{
			Block->bDirty = true;
		}
	}
	Cell.State = ECellState::Idle;
}

void UTrampilotCityCells::Release(FCell& Cell)
{
	if (Cell.Handle.IsValid())
	{
		if (Cell.Handle->IsLoadingInProgress())
		{
			Cell.Handle->CancelHandle();
		}
		else
		{
			Cell.Handle->ReleaseHandle();      // the meshes go with the next garbage collection
		}
		Cell.Handle.Reset();
	}
}

void UTrampilotCityCells::RemoveInstances(TArray<TPair<int32, FPrimitiveInstanceId>>& Instances, const TArray<TObjectPtr<UInstancedStaticMeshComponent>>& Components)
{
	TMap<int32, TArray<FPrimitiveInstanceId>> BySlot;
	for (const TPair<int32, FPrimitiveInstanceId>& Instance : Instances)
	{
		BySlot.FindOrAdd(Instance.Key).Add(Instance.Value);
	}
	for (const TPair<int32, TArray<FPrimitiveInstanceId>>& Slot : BySlot)
	{
		if (Components.IsValidIndex(Slot.Key) && Components[Slot.Key])
		{
			Components[Slot.Key]->RemoveInstancesById(Slot.Value, false);
		}
	}
	Instances.Reset();
}

void UTrampilotCityCells::AddTrees(FCell& Cell)
{
	const bool bTrees = Cell.NumTrees > 0 && TreeComponents.Num() > 0;
	const bool bParked = Cell.NumParked > 0 && CarComponents.Num() > 0;
	const bool bLamps = Cell.NumLamps > 0 && LampComponents.Num() > 0;
	const bool bTram = Cell.NumTram > 0 && LampComponents.Num() > 0;
	if (!bTrees && !bParked && !bLamps && !bTram)
	{
		return;
	}
	FString Text;
	TSharedPtr<FJsonObject> Root;
	if (!FFileHelper::LoadFileToString(Text, *(DataDir / TEXT("Cells") / Cell.Id + TEXT(".json")))
		|| !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) || !Root.IsValid())
	{
		return;
	}
	const TArray<TSharedPtr<FJsonValue>>* Rows = nullptr;
	if (bParked && Root->TryGetArrayField(TEXT("parked"), Rows))
	{
		AddParked(Cell, *Rows);
	}
	if (bLamps && Root->TryGetArrayField(TEXT("lamps"), Rows))
	{
		AddLamps(Cell, *Rows);
	}
	if (bTram && Root->TryGetArrayField(TEXT("tram"), Rows))
	{
		AddTram(Cell, *Rows);
	}
	const TArray<TSharedPtr<FJsonValue>>* Trees = nullptr;
	if (!bTrees || !Root->TryGetArrayField(TEXT("trees"), Trees))
	{
		return;
	}
	TArray<TArray<FTransform>> BySlot;
	BySlot.SetNum(TreeComponents.Num());
	for (const TSharedPtr<FJsonValue>& Value : *Trees)
	{
		const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
		if (!Value->TryGetArray(Row) || Row->Num() < 6)
		{
			continue;
		}
		const double X = (*Row)[0]->AsNumber(), Y = (*Row)[1]->AsNumber(), Z = (*Row)[2]->AsNumber();
		const double Crown = (*Row)[3]->AsNumber(), Height = (*Row)[4]->AsNumber();
		int32 Kind = FMath::Clamp(int32((*Row)[5]->AsNumber() + 0.5), 0, NumTreeKinds - 1);
		// a species whose mesh is missing falls back to the round broadleaf (a conifer stays one)
		if (!TreeComponents[Kind * 2])
		{
			Kind = Kind == 1 ? 1 : 0;
			if (!TreeComponents[Kind * 2])
			{
				continue;
			}
		}
		// As the route's trees: the meshes are 10 m tall with a 6 m crown; each tree is turned a different way.
		// The hash is of the place, so a tree looks the same whenever its cell is loaded.
		const uint32 Hash = CellHash(uint32(int32(X * 10.0)) * 7919u + uint32(int32(Y * 10.0)) * 104729u + 13u);
		const double Variation = 0.9 + (Hash >> 8 & 0xFF) / 255.0 * 0.2;
		const double Wide = FMath::Clamp(Crown / 6.0, 0.35, 3.0) * Variation;
		const FVector Scale(Wide, Wide, FMath::Clamp(Height / 10.0, 0.3, 3.0) * Variation);
		const bool bLarge = TreeComponents[Kind * 2 + 1] && FMath::Max(Scale.X, Scale.Z) > 1.5;
		BySlot[Kind * 2 + (bLarge ? 1 : 0)].Add(FTransform(FRotator(0.0, double(Hash % 360u), 0.0), ToWorld(X, Y, Z), Scale));
	}
	for (int32 Slot = 0; Slot < BySlot.Num(); ++Slot)
	{
		if (BySlot[Slot].Num() == 0)
		{
			continue;
		}
		for (const FPrimitiveInstanceId& Id : TreeComponents[Slot]->AddInstancesById(BySlot[Slot], false, false))
		{
			Cell.Trees.Emplace(Slot, Id);
		}
	}
	ShownTrees += Cell.Trees.Num();
}

void UTrampilotCityCells::AddParked(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows)
{
	TArray<TArray<FTransform>>& Transforms = Cell.ParkedTransforms;
	TArray<TArray<float>>& Floats = Cell.ParkedFloats;
	Transforms.Reset();
	Floats.Reset();
	Transforms.SetNum(CarComponents.Num());
	Floats.SetNum(CarComponents.Num());
	for (const TSharedPtr<FJsonValue>& Value : Rows)
	{
		const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
		if (!Value->TryGetArray(Row) || Row->Num() < 4)
		{
			continue;
		}
		const double X = (*Row)[0]->AsNumber(), Y = (*Row)[1]->AsNumber(), Z = (*Row)[2]->AsNumber(), Heading = (*Row)[3]->AsNumber();
		// the model and paint come from the place, so a car is the same whenever its cell is loaded
		uint32 Seed = CellHash(uint32(int32(X * 10.0)) * 7919u + uint32(int32(Y * 10.0)) * 104729u + 977u);
		int32 Model = TrampilotCars::ParkedModelFor(TrampilotCars::UnitRandom(Seed));
		if (!CarComponents[Model])
		{
			Model = 0;
			if (!CarComponents[Model])
			{
				continue;
			}
		}
		const FLinearColor Paint = TrampilotCars::PaintFor(Model, Seed);
		// heading 0 = east, 90 = north; north is world -Y
		Transforms[Model].Emplace(FRotator(0.0, -Heading, 0.0), ToWorld(X, Y, Z));
		Floats[Model].Append({ Paint.R, Paint.G, Paint.B, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f });
	}
	// TickComponent puts them in the scene when the cell is near enough
}

void UTrampilotCityCells::ShowParked(FCell& Cell)
{
	for (int32 Model = 0; Model < CarComponents.Num() && Model < Cell.ParkedTransforms.Num(); ++Model)
	{
		if (!CarComponents[Model] || Cell.ParkedTransforms[Model].Num() == 0)
		{
			continue;
		}
		const TArray<FPrimitiveInstanceId> Ids = CarComponents[Model]->AddInstancesById(Cell.ParkedTransforms[Model], false, false);
		CarComponents[Model]->SetCustomDataById(Ids, Cell.ParkedFloats[Model]);
		for (const FPrimitiveInstanceId& Id : Ids)
		{
			Cell.Parked.Emplace(Model, Id);
		}
	}
	ShownParked += Cell.Parked.Num();
}

void UTrampilotCityCells::SetLampMaterials(UMaterialInterface* PoleMaterial, UMaterialInterface* HeadMaterial, UMaterialInterface* GlassMaterial,
	UMaterialInterface* LightStoneMaterial, UMaterialInterface* DarkStoneMaterial, UMaterialInterface* WaterMaterial,
	UMaterialInterface* WhitePaintMaterial, UMaterialInterface* BluePaintMaterial, UMaterialInterface* YellowPaintMaterial, UMaterialInterface* KerbMaterial, UMaterialInterface* HydrantMaterial,
	UMaterialInterface* SignalRed, UMaterialInterface* SignalGreen)
{
	AActor* Owner = GetOwner();
	if (!Owner || LampComponents.Num() > 0 || FParse::Param(FCommandLine::Get(), TEXT("NoCellLamps")))
	{
		return;
	}
	UStaticMesh* Cylinder = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
	UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
	if (!Cylinder || !Cube)
	{
		return;
	}
	// 0 pole, 1 arm, 2 lamp panel (the route's lamp head material: it glows at night), 3 shelter glass,
	// 4 light stone, 5 granite and dark parts (benches, ticket machines), 6 fountain water, 7, 8 and 9 white, blue and yellow road paint, 10 kerbs, 11 fire hydrants
	const TPair<UStaticMesh*, UMaterialInterface*> Parts[] = { { Cylinder, PoleMaterial }, { Cube, PoleMaterial }, { Cube, HeadMaterial },
		{ Cube, GlassMaterial ? GlassMaterial : PoleMaterial }, { Cube, LightStoneMaterial ? LightStoneMaterial : PoleMaterial },
		{ Cube, DarkStoneMaterial ? DarkStoneMaterial : PoleMaterial }, { Cube, WaterMaterial ? WaterMaterial : PoleMaterial },
		{ Cube, WhitePaintMaterial ? WhitePaintMaterial : PoleMaterial }, { Cube, BluePaintMaterial ? BluePaintMaterial : PoleMaterial },
		{ Cube, YellowPaintMaterial ? YellowPaintMaterial : PoleMaterial },
		{ Cube, KerbMaterial ? KerbMaterial : PoleMaterial },
		{ Cylinder, HydrantMaterial ? HydrantMaterial : PoleMaterial },
		{ Cube, SignalRed ? SignalRed : HeadMaterial }, { Cube, SignalGreen ? SignalGreen : HeadMaterial } };
	for (const TPair<UStaticMesh*, UMaterialInterface*>& Part : Parts)
	{
		UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(Owner,
			MakeUniqueObjectName(Owner, UInstancedStaticMeshComponent::StaticClass(), TEXT("CellLamps")), RF_Transient);
		Instances->ComponentTags.Add(GeneratedTag);
		Instances->SetupAttachment(Parent);
		Instances->SetStaticMesh(Part.Key);
		Instances->SetMaterial(0, Part.Value);
		Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		// road paint (parts 7 to 9, some 300 000 lines) only near the camera: drawn to 300 m it cost 14 ms a frame
		Instances->SetCullDistances(0, LampComponents.Num() >= 12 ? 30000 : LampComponents.Num() >= 10 ? 15000 : LampComponents.Num() >= 7 ? 8000 : 30000);
		Instances->SetCastShadow(false);           // thin poles: their shadows cost the shadow map more than they show
		Instances->bAffectDistanceFieldLighting = false;     // nor in the distance fields and Lumen's scene: too thin to matter there
		Instances->bAffectDynamicIndirectLighting = false;
		Instances->SetVisibleInRayTracing(false);
		Instances->RegisterComponent();
		LampComponents.Add(Instances);
	}
	// 21: bicycles parked at the stands (SM_Bicycle, Tools/build-street-life.py), the frame colour in custom data 0-2
	auto AddBikes = [&]()
	{
		if (UStaticMesh* Bike = FParse::Param(FCommandLine::Get(), TEXT("NoStreetKit")) ? nullptr
				: LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Street/SM_Bicycle.SM_Bicycle"), nullptr, LOAD_NoWarn | LOAD_Quiet))
		{
			UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(Owner,
				MakeUniqueObjectName(Owner, UInstancedStaticMeshComponent::StaticClass(), TEXT("CellBikes")), RF_Transient);
			Instances->ComponentTags.Add(GeneratedTag);
			Instances->SetupAttachment(Parent);
			Instances->SetStaticMesh(Bike);
			Instances->SetNumCustomDataFloats(8);
			Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			Instances->SetCullDistances(0, 8000);
			Instances->SetCastShadow(false);
			Instances->bAffectDistanceFieldLighting = false;
			Instances->bAffectDynamicIndirectLighting = false;
			Instances->SetVisibleInRayTracing(false);
			Instances->RegisterComponent();
			LampComponents.Add(Instances);
		}
		else
		{
			LampComponents.Add(nullptr);
		}
	};
	// the street-furniture kit (Tools/build-street-kit.py, /Game/Street/Kit): 14 bench, 15 bin, 16 hydrant, 17 signal lit
	// red, 18 bicycle hoop, 19 recycling container, 20 signal lit green, (21 the bicycles, below), 22 ticket machine,
	// 23 departure display, 24 poster case, 25 stop pole, 26 a 1 m bay of a stop shelter, 27 a shelter post, 28 a lamp
	// hung on a span wire, 29 the luminaire at a lamp arm's end (their diffuser takes the lamp head material), 30 an overhead line mast (10 m,
	// scaled to its height), 31 a bollard, 32 an old-town wall lantern on its bracket, 33 a pedestrian-crossing sign 4.11, 34 a street-name plate on a house wall, 35 a drain grating, 36 a manhole cover, 37-39 a street sign on its post (tall, round, square), 40 a house-number plate, 41 an overhead line tensioner, 42 a tree grate; a part whose mesh is missing stays empty and the
	// boxes above draw the thing instead. The lenses' material reads its Force parameter: 1 lit, 0 dark.
	static const TCHAR* KitNames[] = { TEXT("Bench"), TEXT("Bin"), TEXT("Hydrant"), TEXT("Signal"), TEXT("BikeHoop"), TEXT("Container"), TEXT("Signal"),
		nullptr, TEXT("TicketMachine"), TEXT("Display"), TEXT("PosterCase"), TEXT("StopPole"), TEXT("ShelterBay"), TEXT("ShelterPost"),
		TEXT("SpanLamp"), TEXT("ArmLamp"), TEXT("Mast"), TEXT("Bollard"), TEXT("WallLantern"), TEXT("CrossingSign"), TEXT("StreetPlate"), TEXT("Grating"), TEXT("Manhole"),
		TEXT("SignRect"), TEXT("SignRound"), TEXT("SignSquare"), TEXT("HousePlate"), TEXT("Tensioner"), TEXT("TreeGrate") };
	for (int32 Index = 0; Index < UE_ARRAY_COUNT(KitNames); ++Index)
	{
		if (!KitNames[Index])
		{
			AddBikes();
			continue;
		}
		const FString Name = KitNames[Index];
		UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Street/Kit/SM_Kit_%s.SM_Kit_%s"), *Name, *Name));
		if (!Mesh || FParse::Param(FCommandLine::Get(), TEXT("NoStreetKit")))
		{
			LampComponents.Add(nullptr);
			continue;
		}
		UInstancedStaticMeshComponent* Instances = NewObject<UInstancedStaticMeshComponent>(Owner,
			MakeUniqueObjectName(Owner, UInstancedStaticMeshComponent::StaticClass(), TEXT("CellKit")), RF_Transient);
		Instances->ComponentTags.Add(GeneratedTag);
		Instances->SetupAttachment(Parent);
		Instances->SetStaticMesh(Mesh);
		if (Name == TEXT("StopPole") || Name == TEXT("StreetPlate") || Name == TEXT("HousePlate") || (Name.StartsWith(TEXT("Sign")) && Name != TEXT("Signal")))
		{
			Instances->SetNumCustomDataFloats(1);           // the name plate's cell in the atlas (M_KitName)
		}
		if (Name == TEXT("Signal"))
		{
			const bool bGreen = Index == 6;
			for (const TPair<const TCHAR*, bool>& Lens : { TPair<const TCHAR*, bool>(TEXT("LensRed"), !bGreen),
					TPair<const TCHAR*, bool>(TEXT("LensAmber"), false), TPair<const TCHAR*, bool>(TEXT("LensGreen"), bGreen) })
			{
				const int32 Slot = Mesh->GetMaterialIndex(FName(Lens.Key));
				if (Slot != INDEX_NONE)
				{
					UMaterialInstanceDynamic* Lit = UMaterialInstanceDynamic::Create(Mesh->GetMaterial(Slot), this);
					Lit->SetScalarParameterValue(TEXT("Force"), Lens.Value ? 1.0f : 0.0f);
					Instances->SetMaterial(Slot, Lit);
				}
			}
		}
		const bool bLamp = Name.EndsWith(TEXT("Lamp")) || Name == TEXT("WallLantern");
		if (bLamp && HeadMaterial)
		{
			const int32 Slot = Mesh->GetMaterialIndex(FName(TEXT("LampLens")));
			if (Slot != INDEX_NONE)
			{
				Instances->SetMaterial(Slot, HeadMaterial);      // glows at night with the route's lamps
			}
		}
		Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Instances->SetCullDistances(0, (Name == TEXT("Signal") || bLamp) ? 30000 : (Name == TEXT("Bollard") || Name == TEXT("CrossingSign") || (Name.StartsWith(TEXT("Sign")) && Name != TEXT("Signal"))) ? 8000 : Name == TEXT("HousePlate") ? 3000 : (Name == TEXT("StreetPlate") || Name == TEXT("Grating") || Name == TEXT("Manhole") || Name == TEXT("TreeGrate")) ? 6000 : 15000);
		Instances->SetCastShadow((Index >= 8 && !bLamp && Name != TEXT("Mast") && Name != TEXT("Bollard") && Name != TEXT("CrossingSign") && Name != TEXT("StreetPlate") && Name != TEXT("Grating") && Name != TEXT("Manhole") && Name != TEXT("HousePlate") && Name != TEXT("Tensioner") && Name != TEXT("TreeGrate") && !(Name.StartsWith(TEXT("Sign")) && Name != TEXT("Signal"))) || Name == TEXT("Container") || Name == TEXT("Bench"));
		Instances->bAffectDistanceFieldLighting = false;
		Instances->bAffectDynamicIndirectLighting = false;
		Instances->SetVisibleInRayTracing(false);
		Instances->RegisterComponent();
		LampComponents.Add(Instances);
	}
	// cells already shown get their lights now
	for (FCell& Cell : Cells)
	{
		if (Cell.State == ECellState::Shown && (Cell.NumLamps > 0 || Cell.NumTram > 0))
		{
			FString Text;
			TSharedPtr<FJsonObject> Root;
			const TArray<TSharedPtr<FJsonValue>>* Rows = nullptr;
			if (FFileHelper::LoadFileToString(Text, *(DataDir / TEXT("Cells") / Cell.Id + TEXT(".json")))
				&& FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) && Root.IsValid())
			{
				if (Root->TryGetArrayField(TEXT("lamps"), Rows))
				{
					AddLamps(Cell, *Rows);
				}
				if (Root->TryGetArrayField(TEXT("tram"), Rows))
				{
					AddTram(Cell, *Rows);
				}
			}
		}
	}
}

void UTrampilotCityCells::AddLamps(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows)
{
	// As the route's lamps away from the tracks: an 8 m pole (15 cm thick), an arm of 1.5 m towards the street at
	// 8.1 m, the lamp at its end. The basic shapes are 1 m: the cylinder centred, the cube centred.
	TArray<FTransform> Transforms[3];
	TArray<FTransform> SpanLamps, ArmLamps, Lanterns;     // the kit's luminaires (parts 28, 29, 32) where they are loaded
	const bool bKitLamps = LampComponents.IsValidIndex(29) && LampComponents[28] && LampComponents[29];
	const bool bLanterns = LampComponents.IsValidIndex(32) && LampComponents[32];
	for (const TSharedPtr<FJsonValue>& Value : Rows)
	{
		const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
		if (!Value->TryGetArray(Row) || Row->Num() < 4)
		{
			continue;
		}
		const FVector Base = ToWorld((*Row)[0]->AsNumber(), (*Row)[1]->AsNumber(), (*Row)[2]->AsNumber());
		const double Heading = (*Row)[3]->AsNumber();
		const FRotator Turn(0.0, -Heading, 0.0);           // heading 0 = east, 90 = north; north is world -Y
		const FVector Out = Turn.Vector();
		const int32 Mount = Row->Num() > 4 ? FMath::RoundToInt((*Row)[4]->AsNumber()) : 0;
		if (Mount == 2 && Row->Num() > 8)
		{
			// mount 2: hung over the middle of the street on a span wire across it (heading = the wire), 7.5 m up,
			// made fast to the walls either side or to a pole
			const double Back = (*Row)[5]->AsNumber() * 100.0, Ahead = (*Row)[6]->AsNumber() * 100.0;
			const FVector Wire = Base + FVector(0.0, 0.0, 750.0);
			Transforms[1].Emplace(Turn, Wire + Out * ((Ahead - Back) * 0.5), FVector((Back + Ahead) / 100.0, 0.02, 0.02));
			if ((*Row)[7]->AsNumber() > 0.5)
			{
				Transforms[0].Emplace(FRotator::ZeroRotator, Base - Out * Back + FVector(0.0, 0.0, 400.0), FVector(0.15, 0.15, 8.0));
			}
			if ((*Row)[8]->AsNumber() > 0.5)
			{
				Transforms[0].Emplace(FRotator::ZeroRotator, Base + Out * Ahead + FVector(0.0, 0.0, 400.0), FVector(0.15, 0.15, 8.0));
			}
			if (bKitLamps)
			{
				SpanLamps.Emplace(Turn, Wire, FVector::OneVector);
			}
			else
			{
				Transforms[1].Emplace(Turn, Wire - FVector(0.0, 0.0, 20.0), FVector(0.03, 0.03, 0.4));
				Transforms[2].Emplace(Turn, Wire - FVector(0.0, 0.0, 50.0), FVector(0.5, 0.5, 0.22));
			}
			Cell.LampLights.Add(Wire - FVector(0.0, 0.0, 70.0));
			continue;
		}
		// mount 1: on a building's wall: a bracket 6 m up, no pole; mount 3 the same in the old town's lanes, where the
		// kit has an iron lantern for it
		const bool bWall = Mount == 1 || Mount == 3;
		if (Mount == 3 && bLanterns)
		{
			Lanterns.Emplace(Turn, Base + FVector(0.0, 0.0, 600.0), FVector::OneVector);
			Cell.LampLights.Add(Base + Out * 85.0 + FVector(0.0, 0.0, 553.0));
			continue;
		}
		const double Up = bWall ? 600.0 : 800.0;
		// a pole at the kerb may reach further over the road (the row's sixth value, m)
		const double Arm = (!bWall && Row->Num() > 5) ? FMath::Clamp((*Row)[5]->AsNumber(), 0.5, 5.0) * 100.0 : 150.0;
		if (!bWall)
		{
			Transforms[0].Emplace(FRotator::ZeroRotator, Base + FVector(0.0, 0.0, 400.0), FVector(0.15, 0.15, 8.0));
		}
		Transforms[1].Emplace(Turn, Base + Out * (Arm * 0.5) + FVector(0.0, 0.0, Up + 8.0), FVector(Arm / 100.0, 0.06, 0.06));
		if (bKitLamps)
		{
			ArmLamps.Emplace(Turn, Base + Out * Arm + FVector(0.0, 0.0, Up + 8.0), FVector::OneVector);
		}
		else
		{
			Transforms[2].Emplace(Turn, Base + Out * Arm + FVector(0.0, 0.0, Up + 2.0), FVector(0.6, 0.24, 0.08));
		}
		Cell.LampLights.Add(Base + Out * Arm + FVector(0.0, 0.0, Up - 10.0));
	}
	for (int32 Part = 0; Part < 3 && Part < LampComponents.Num(); ++Part)
	{
		if (!LampComponents[Part] || Transforms[Part].Num() == 0)
		{
			continue;
		}
		for (const FPrimitiveInstanceId& Id : LampComponents[Part]->AddInstancesById(Transforms[Part], false, false))
		{
			Cell.Lamps.Emplace(Part, Id);
		}
	}
	for (const TPair<int32, TArray<FTransform>*>& Kit : { TPair<int32, TArray<FTransform>*>(28, &SpanLamps), TPair<int32, TArray<FTransform>*>(29, &ArmLamps),
			TPair<int32, TArray<FTransform>*>(32, &Lanterns) })
	{
		if (Kit.Value->Num() > 0)
		{
			for (const FPrimitiveInstanceId& Id : LampComponents[Kit.Key]->AddInstancesById(*Kit.Value, false, false))
			{
				Cell.Lamps.Emplace(Kit.Key, Id);
			}
		}
	}
}

void UTrampilotCityCells::AddTram(FCell& Cell, const TArray<TSharedPtr<FJsonValue>>& Rows)
{
	// The tram network off the route with the lamps' parts and metal (stop shelters with their glass too): rails as steel strips 6.5 cm wide in the street,
	// contact and span wires as 1.5 cm bars, masts as 25 cm cylinders. Rows: kind, x0, y0, z0, x1, y1, z1 (m).
	TArray<FTransform> Transforms[2];
	TArray<FTransform> Glass;
	TArray<FTransform> More[43];
	TArray<float> PoleNames;             // the stop poles' name cells in More[25] (atlas T_Kit_StopNames, 0 = blank)
	TArray<float> PlateNames;            // the street plates' name cells in More[34] (atlas T_Kit_StreetNames)
	TArray<float> HouseNumbers;          // the house-number plates' cells in More[40] (atlas T_Kit_HouseNumbers)
	TArray<float> SignFaces[3];          // the street signs' faces in More[37..39] (atlas T_Kit_SignFaces: front + 64 * back)
	TArray<float> BikeColours;           // 8 floats per bicycle in More[21]          // the stops' furniture, the fountains and the parking spaces' paint, by lamp part
	static const bool bNoPaint = FParse::Param(FCommandLine::Get(), TEXT("NoCellPaint"));     // for frame-time tests
	static const bool bNoTram = FParse::Param(FCommandLine::Get(), TEXT("NoCellTram"));
	for (const TSharedPtr<FJsonValue>& Value : Rows)
	{
		const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
		if (!Value->TryGetArray(Row) || Row->Num() < 7)
		{
			continue;
		}
		const int32 Kind = FMath::RoundToInt((*Row)[0]->AsNumber());
		if ((bNoPaint && Kind >= 11 && Kind != 17) || (bNoTram && Kind <= 4))
		{
			continue;
		}
		const FVector A = ToWorld((*Row)[1]->AsNumber(), (*Row)[2]->AsNumber(), (*Row)[3]->AsNumber());
		const FVector B = ToWorld((*Row)[4]->AsNumber(), (*Row)[5]->AsNumber(), (*Row)[6]->AsNumber());
		if ((Kind >= 5 && Kind <= 10) || (Kind >= 20 && Kind <= 38))
		{
			// what stands at the stops and the public fountains: A where it stands, B a metre along its front,
			// the last number the fountain's shape * 10 + stone or the bench's length (m)
			FVector Along = B - A;
			Along.Z = 0.0;
			if (!Along.Normalize())
			{
				Along = FVector::ForwardVector;
			}
			const FVector Side = FVector::CrossProduct(FVector::UpVector, Along);
			const FRotator Turn = FRotationMatrix::MakeFromXZ(Along, FVector::UpVector).Rotator();
			const double Value6 = (*Row)[6]->AsNumber();
			// a box (cm) centred X along, Y to the side and Z up from where it stands
			auto Box = [&](int32 Part, double X, double Y, double Z, double SX, double SY, double SZ)
			{
				More[Part].Emplace(Turn, A + Along * X + Side * Y + FVector(0.0, 0.0, Z), FVector(SX / 100.0, SY / 100.0, SZ / 100.0));
			};
			// a kit mesh for this part, if it was imported: placed where the thing stands, turned like the boxes
			auto Kit = [&](int32 Part, double X = 0.0, double ScaleX = 1.0) -> bool
			{
				if (!LampComponents.IsValidIndex(Part) || !LampComponents[Part])
				{
					return false;
				}
				More[Part].Emplace(Turn, A + Along * X, FVector(ScaleX, 1.0, 1.0));
				return true;
			};
			switch (Kind)
			{
			case 5:
			{
				const int32 Shape = FMath::RoundToInt(Value6) / 10;
				const int32 Stone = FMath::RoundToInt(Value6) % 10 == 1 ? 4 : 5;
				if (Shape == 2)
				{
					// the bronze emergency-water fountain: a small basin by a slim column
					Box(5, 0.0, 0.0, 22.0, 60.0, 50.0, 44.0);
					Box(6, 0.0, 0.0, 44.5, 50.0, 40.0, 1.0);
					Box(5, -40.0, 0.0, 60.0, 18.0, 18.0, 120.0);
				}
				else
				{
					// a stone trough with water and the column at one end with its spout
					Box(Stone, 0.0, 0.0, 37.5, 220.0, 95.0, 75.0);
					Box(6, 0.0, 0.0, 75.5, 200.0, 75.0, 1.2);
					Box(Stone, -127.0, 0.0, 75.0, 34.0, 34.0, 150.0);
					Box(0, -95.0, 0.0, 115.0, 32.0, 4.0, 4.0);
				}
				break;
			}
			case 6:
			{
				const double Length = FMath::Clamp(Value6, 0.8, 4.0) * 100.0;
				if (Kit(14, 0.0, Length / 180.0))
				{
					break;
				}
				Box(5, 0.0, 0.0, 45.0, Length, 42.0, 5.0);
				Box(5, 0.0, -19.0, 72.0, Length, 4.0, 32.0);
				for (const double End : { -1.0, 1.0 })
				{
					Box(0, End * (Length * 0.5 - 15.0), 0.0, 22.0, 5.0, 42.0, 44.0);
				}
				break;
			}
			case 7:
				if (Kit(15))
				{
					break;
				}
				Box(0, 0.0, 0.0, 50.0, 36.0, 30.0, 70.0);
				Box(0, 0.0, -18.0, 45.0, 6.0, 6.0, 90.0);
				break;
			case 8:
				if (Kit(22))
				{
					break;
				}
				Box(5, 0.0, 0.0, 85.0, 60.0, 42.0, 170.0);
				Box(2, 0.0, 21.5, 125.0, 34.0, 1.0, 26.0);       // the screen
				break;
			case 9:
				if (Kit(23))
				{
					break;
				}
				Box(0, 0.0, 0.0, 135.0, 8.0, 8.0, 270.0);
				Box(5, 0.0, 0.0, 262.0, 115.0, 12.0, 46.0);
				Box(2, 0.0, 6.5, 262.0, 105.0, 1.0, 36.0);       // the departures, lit
				break;
			case 21:
			{
				// a row of bicycle stands, 80 cm apart: bent steel hoops across the row, 80 cm high and 70 cm wide
				const int32 Stands = FMath::Clamp(FMath::RoundToInt(Value6), 1, 20);
				for (int32 Stand = 0; Stand < Stands; ++Stand)
				{
					const double X = (Stand - (Stands - 1) * 0.5) * 80.0;
					if (Kit(18, X))
					{
						// about every other stand has a bicycle beside it, across the row, now one way, now the other
						const uint32 Hash = HashCombineFast(GetTypeHash(A), uint32(Stand) * 2654435761u);
						if (Hash % 100u < 55u && LampComponents.IsValidIndex(21) && LampComponents[21])
						{
							const FVector Across = (Hash & 0x100u) ? Side : -Side;
							const FRotator Facing = FRotationMatrix::MakeFromXZ(Across, FVector::UpVector).Rotator() + FRotator(0.0, 0.0, 3.0 + (Hash >> 9) % 4u);
							More[21].Emplace(Facing, A + Along * (X + 18.0) + Across * 20.0, FVector::OneVector);
							static const FLinearColor Frames[] = { FLinearColor(0.02f, 0.02f, 0.025f), FLinearColor(0.6f, 0.6f, 0.6f), FLinearColor(0.35f, 0.03f, 0.03f),
								FLinearColor(0.03f, 0.08f, 0.25f), FLinearColor(0.05f, 0.18f, 0.08f), FLinearColor(0.45f, 0.40f, 0.30f), FLinearColor(0.75f, 0.74f, 0.70f) };
							const FLinearColor C = Frames[(Hash >> 12) % UE_ARRAY_COUNT(Frames)];
							BikeColours.Append({ C.R, C.G, C.B, 0.5f, 0.0f, 0.0f, 0.0f, 0.0f });
						}
						continue;
					}
					Box(1, X, -35.0, 40.0, 4.0, 4.0, 80.0);
					Box(1, X, 35.0, 40.0, 4.0, 4.0, 80.0);
					Box(1, X, 0.0, 80.0, 4.0, 74.0, 4.0);
				}
				break;
			}
			case 24:
			case 26:
			{
				// a cabinet by the track or at a stop (24), a switch-drive cover in the road (26): the size packed into the
				// last number as height cm * 1e6 + length cm * 1e3 + depth cm
				const int64 Packed = FMath::RoundToInt64(Value6);
				const double Height = FMath::Clamp(double(Packed / 1000000), 1.0, 250.0);
				const double Length = FMath::Clamp(double((Packed / 1000) % 1000), 10.0, 600.0);
				const double Depth = FMath::Clamp(double(Packed % 1000), 10.0, 600.0);
				if (Kind == 24)
				{
					Box(10, 0.0, 0.0, Height * 0.5, Length, Depth, Height);
					Box(5, 0.0, 0.0, Height + 1.5, Length + 3.0, Depth + 3.0, 3.0);
				}
				else
				{
					Box(5, 0.0, 0.0, 1.0, Length, Depth, 2.0);
				}
				break;
			}
			case 25:
				// a tactile warning plate at a stop: a light grooved slab flush with the platform
				Box(7, 0.0, 0.0, 0.8, 90.0, 90.0, 1.6);
				break;
			case 23:
			{
				// a recycling point: a row of large containers 1.6 m apart, each a dark box with a lighter lid
				const int32 Count = FMath::Clamp(FMath::RoundToInt(Value6), 1, 8);
				for (int32 Bin = 0; Bin < Count; ++Bin)
				{
					const double X = (Bin - (Count - 1) * 0.5) * 160.0;
					if (Kit(19, X))
					{
						continue;
					}
					Box(5, X, 0.0, 70.0, 140.0, 140.0, 140.0);
					Box(4, X, 0.0, 145.0, 120.0, 120.0, 10.0);
				}
				break;
			}
			case 22:
			{
				// a traffic-light post: a grey column 3.3 m high with a dark three-lamp head looking each way along the
				// street, the lit lamp red or green (the last number 1 for green)
				const bool bGreen = Value6 > 0.5;
				if (Kit(bGreen ? 20 : 17))
				{
					break;
				}
				Box(0, 0.0, 0.0, 165.0, 13.0, 13.0, 330.0);
				for (const double Way : { -1.0, 1.0 })
				{
					Box(5, Way * 14.0, 0.0, 265.0, 25.0, 32.0, 95.0);
					Box(bGreen ? 13 : 12, Way * 27.5, 0.0, bGreen ? 237.0 : 293.0, 2.0, 15.0, 15.0);
				}
				break;
			}
			case 20:
				// an above-ground fire hydrant: a red column with its cap and two outlets
				if (Kit(16))
				{
					break;
				}
				Box(11, 0.0, 0.0, 40.0, 16.0, 16.0, 80.0);
				Box(11, 0.0, 0.0, 84.0, 20.0, 20.0, 8.0);
				Box(11, 0.0, 0.0, 55.0, 34.0, 8.0, 8.0);
				break;
			case 27:
				// a stop pole (haltestellen_sipf): the green H sign; the kit's pole stands 19 cm behind its origin
				if (Kit(25, 19.0))
				{
					PoleNames.Add(float(FMath::RoundToInt(Value6)));
				}
				break;
			case 28:
				// a bollard (OpenStreetMap barrier=bollard)
				if (!Kit(31))
				{
					Box(0, 0.0, 0.0, 45.0, 11.0, 11.0, 90.0);
				}
				break;
			case 29:
				// signal 4.11 at a pedestrian crossing: B lies along the crossing, the kit's plate looks along the street
				if (!Kit(33))
				{
					Box(0, 0.0, 0.0, 142.0, 6.0, 6.0, 284.0);
				}
				break;
			case 30:
				// a street-name plate on a house wall (A 3 cm out from the wall, B along it); no box without the kit
				if (Kit(34))
				{
					PlateNames.Add(float(FMath::RoundToInt(Value6)));
				}
				break;
			case 33:
			case 34:
			case 35:
				// a street sign on its post (tall zone sign, round, square): B lies away from the road, so the front
				// face looks towards the traffic it is meant for; the last number front + 64 * back in T_Kit_SignFaces
				if (Kit(37 + Kind - 33))
				{
					SignFaces[Kind - 33].Add(float(FMath::RoundToInt(Value6)));
				}
				break;
			case 37:
				// an overhead line's spring tensioner on its mast, turned along the anchored wire (X from A to B)
				Kit(41);
				break;
			case 36:
				// a house-number plate beside an entrance (as the street plates)
				if (Kit(40))
				{
					HouseNumbers.Add(float(FMath::RoundToInt(Value6)));
				}
				break;
			case 31:
			case 32:
			case 38:
			{
				// a drain grating in the gutter, a manhole cover in the road (kit only: cast iron lying in the asphalt),
				// tilted with the road along the kerb (B is 1 m along it at the ground's height)
				// (38: a cast-iron tree grate round a street tree's trunk, square to the edge of the paving)
				const int32 Part = Kind == 31 ? 35 : Kind == 32 ? 36 : 42;
				if (LampComponents.IsValidIndex(Part) && LampComponents[Part])
				{
					FVector Slope = B - A;
					Slope.Z = FMath::Clamp(Slope.Z, -0.25 * Slope.Size2D(), 0.25 * Slope.Size2D());
					More[Part].Emplace(FRotationMatrix::MakeFromXZ(Slope.GetSafeNormal(), FVector::UpVector).Rotator(), A, FVector::OneVector);
				}
				break;
			}
			default:
				if (Kit(24))
				{
					break;
				}
				Box(0, 0.0, 0.0, 122.0, 130.0, 12.0, 196.0);
				Box(2, 0.0, 0.0, 127.0, 120.0, 14.0, 178.0);      // the poster, lit from behind at night
				break;
			}
			continue;
		}
		if (Kind == 4)
		{
			// a stop shelter: steel roof 2.4 m up on two posts at the back, glass back wall (as the route's)
			const FVector Back = B - FVector(0.0, 0.0, B.Z - A.Z);
			FVector Out = Back - A;
			const double HalfDepth = Out.Size();
			const double Length = (*Row)[6]->AsNumber() * 100.0;
			if (HalfDepth < 10.0 || Length < 100.0)
			{
				continue;
			}
			Out /= HalfDepth;
			const FVector Along = FVector::CrossProduct(FVector::UpVector, Out);
			const FRotator Turn = FRotationMatrix::MakeFromXZ(Along, FVector::UpVector).Rotator();
			if (LampComponents.IsValidIndex(27) && LampComponents[26] && LampComponents[27])
			{
				// the kit's shelter (Tools/build-street-kit.py): 1 m bays (X along, +Y the open side, 2 m deep, Y scaled
				// to the depth) and posts along the back wall, at both ends and about every 3.5 m
				const int32 Bays = FMath::Max(1, FMath::RoundToInt(Length / 100.0));
				const double Bay = Length / Bays;
				for (int32 Index = 0; Index < Bays; ++Index)
				{
					More[26].Emplace(Turn, A + Along * ((Index + 0.5) * Bay - Length * 0.5), FVector(Bay / 100.0, HalfDepth / 100.0, 1.0));
				}
				// the end posts 20 cm in from the ends (their head plates would stick out past the roof)
				const int32 Gaps = FMath::Max(1, FMath::RoundToInt((Length - 40.0) / 350.0));
				for (int32 Index = 0; Index <= Gaps; ++Index)
				{
					More[27].Emplace(Turn, A + Along * (-(Length * 0.5 - 20.0) + Index * (Length - 40.0) / Gaps) + Out * (HalfDepth - 5.0), FVector::OneVector);
				}
				continue;
			}
			Transforms[1].Emplace(Turn, A + FVector(0.0, 0.0, 244.0), FVector(Length / 100.0 + 0.2, HalfDepth / 50.0 + 0.1, 0.12));
			for (const double Side : { -1.0, 1.0 })
			{
				Transforms[0].Emplace(FRotator::ZeroRotator, A + Along * (Side * (Length * 0.5 - 10.0)) + Out * (HalfDepth - 5.0) + FVector(0.0, 0.0, 119.0),
					FVector(0.08, 0.08, 2.38));
			}
			Glass.Emplace(Turn, A + Out * (HalfDepth - 4.0) + FVector(0.0, 0.0, 120.0), FVector(Length / 100.0 - 0.16, 0.03, 2.16));
			continue;
		}
		if (Kind == 3)
		{
			const double Tall = FMath::Max(B.Z - A.Z, 100.0);
			if (LampComponents.IsValidIndex(30) && LampComponents[30])
			{
				More[30].Emplace(FRotator::ZeroRotator, A, FVector(1.0, 1.0, Tall / 1000.0));
				continue;
			}
			Transforms[0].Emplace(FRotator::ZeroRotator, A + FVector(0.0, 0.0, Tall * 0.5), FVector(0.25, 0.25, Tall / 100.0));
			continue;
		}
		const FVector Span = B - A;
		const double Length = Span.Size();
		if (Length < 1.0)
		{
			continue;
		}
		if (Kind == 17)
		{
			// a granite kerb piece where the pavement meets the road
			More[10].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0 + 0.02, 0.15, 0.12));
			continue;
		}
		if (Kind == 16)
		{
			// a tram stop's bar across the track, 30 cm wide
			More[7].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0, 0.3, 0.01));
			continue;
		}
		if (Kind == 15)
		{
			// a dash of a white centre line, 12 cm wide
			More[7].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0, 0.12, 0.01));
			continue;
		}
		if (Kind == 14)
		{
			// a dash of a cycle lane's yellow line, 12 cm wide
			More[9].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0, 0.12, 0.01));
			continue;
		}
		if (Kind == 13)
		{
			// a bar of a pedestrian crossing: yellow, 50 cm wide
			More[9].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0, 0.5, 0.01));
			continue;
		}
		if (Kind == 11 || Kind == 12)
		{
			// a painted line of a parking space's outline, 10 cm wide, white or blue zone
			More[Kind == 11 ? 7 : 8].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0 + 0.1, 0.1, 0.01));
			continue;
		}
		const double Thick = Kind == 0 ? 0.065 : 0.015;
		const double High = Kind == 0 ? 0.02 : 0.015;
		Transforms[1].Emplace(Span.Rotation(), (A + B) * 0.5, FVector(Length / 100.0, Thick, High));
	}
	for (int32 Part = 0; Part < 2 && Part < LampComponents.Num(); ++Part)
	{
		if (!LampComponents[Part] || Transforms[Part].Num() == 0)
		{
			continue;
		}
		for (const FPrimitiveInstanceId& Id : LampComponents[Part]->AddInstancesById(Transforms[Part], false, false))
		{
			Cell.Lamps.Emplace(Part, Id);
		}
	}
	if (Glass.Num() > 0 && LampComponents.Num() > 3 && LampComponents[3])
	{
		for (const FPrimitiveInstanceId& Id : LampComponents[3]->AddInstancesById(Glass, false, false))
		{
			Cell.Lamps.Emplace(3, Id);
		}
	}
	for (int32 Part = 0; Part < UE_ARRAY_COUNT(More) && Part < LampComponents.Num(); ++Part)
	{
		if (!LampComponents[Part] || More[Part].Num() == 0)
		{
			continue;
		}
		const TArray<FPrimitiveInstanceId> Ids = LampComponents[Part]->AddInstancesById(More[Part], false, false);
		for (int32 Index = 0; Index < Ids.Num(); ++Index)
		{
			Cell.Lamps.Emplace(Part, Ids[Index]);
			if (Part == 25 && PoleNames.IsValidIndex(Index))
			{
				LampComponents[Part]->SetCustomDataById(Ids[Index], MakeArrayView(PoleNames.GetData() + Index, 1));
			}
			if (Part == 40 && HouseNumbers.IsValidIndex(Index))
			{
				LampComponents[Part]->SetCustomDataById(Ids[Index], MakeArrayView(HouseNumbers.GetData() + Index, 1));
			}
			if (Part >= 37 && Part <= 39 && SignFaces[Part - 37].IsValidIndex(Index))
			{
				LampComponents[Part]->SetCustomDataById(Ids[Index], MakeArrayView(SignFaces[Part - 37].GetData() + Index, 1));
			}
			if (Part == 34 && PlateNames.IsValidIndex(Index))
			{
				LampComponents[Part]->SetCustomDataById(Ids[Index], MakeArrayView(PlateNames.GetData() + Index, 1));
			}
			if (Part == 21 && BikeColours.Num() >= (Index + 1) * 8)
			{
				LampComponents[Part]->SetCustomDataById(Ids[Index], MakeArrayView(BikeColours.GetData() + Index * 8, 8));
			}
		}
	}
}

void UTrampilotCityCells::GatherLampLights(TArray<FVector>& Out) const
{
	for (const FCell& Cell : Cells)
	{
		Out.Append(Cell.LampLights);
	}
}

void UTrampilotCityCells::OnComponentDestroyed(bool bDestroyingHierarchy)
{
	// The components made here carry the route's tag and go with the route's other generated parts; the loads end here.
	for (FCell& Cell : Cells)
	{
		Release(Cell);
	}
	Super::OnComponentDestroyed(bDestroyingHierarchy);
}
